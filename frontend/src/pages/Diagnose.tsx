import { useEffect, useRef, useState } from 'react';
import { api } from '../api';

interface Gap { report_id: string; question_id: string; gap_type: string; severity: string; evidence: string }

export default function Diagnose() {
  const [gaps, setGaps] = useState<Gap[]>([]);
  const [err, setErr] = useState('');

  const last = useRef('');
  const load = () => {
    api.gaps().then((d) => {
      const s = JSON.stringify(d);
      if (s !== last.current) { last.current = s; setGaps(d); }
    }).catch((e) => setErr(String(e)));
  };
  // 评测运行异步产出缺口：每 5s 自动刷新，新缺口实时出现
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, []);

  return (
    <div>
      <h1 className="page-title">缺口诊断</h1>
      <div className="page-sub">规则化（非模型）：visibility / fact_support / coverage · 由「评测运行」全流程自动产出，本页只展示</div>
      {err && <div className="error">{err}</div>}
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