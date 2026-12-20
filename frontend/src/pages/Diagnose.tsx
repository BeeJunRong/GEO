import { useEffect, useState } from 'react';
import { api } from '../api';

interface Gap { report_id: string; question_id: string; gap_type: string; severity: string; evidence: string }

export default function Diagnose() {
  const [gaps, setGaps] = useState<Gap[]>([]);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');

  const load = () => { api.gaps().then(setGaps).catch((e) => setErr(String(e))); };
  useEffect(load, []);

  const run = async () => {
    setErr('');
    try { const r = await api.diagnose(); setMsg(`诊断完成：gaps=${r.gaps} ${JSON.stringify(r.by_type)}`); load(); }
    catch (e) { setErr(String(e)); }
  };

  return (
    <div>
      <h1 className="page-title">缺口诊断</h1>
      <div className="page-sub">规则化（非模型）：visibility / fact_support / coverage · 可追溯</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="card">{msg}</div>}
      <div className="toolbar"><button className="btn btn-primary" onClick={run}>运行诊断</button></div>
      {gaps.length === 0 ? <div className="empty">暂无缺口</div> : (
        <table>
          <thead><tr><th>report_id</th><th>问句</th><th>类型</th><th>严重度</th><th>证据</th></tr></thead>
          <tbody>{gaps.map((g) => (
            <tr key={g.report_id}>
              <td><code>{g.report_id}</code></td><td>{g.question_id}</td><td>{g.gap_type}</td>
              <td>{g.severity}</td><td className="muted">{g.evidence}</td>
            </tr>))}
          </tbody>
        </table>
      )}
    </div>
  );
}