import { useEffect, useState } from 'react';
import { api } from '../api';

interface Comp {
  comparison_id?: string; base_round: number; cur_round: number;
  delta_total: number | null; delta_mention: number | null; change_label?: string;
}

export default function Retest({ role = 'admin' }: { role?: string }) {
  const [comps, setComps] = useState<Comp[]>([]);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');

  const load = () => { api.comparisons().then(setComps).catch((e) => setErr(String(e))); };
  useEffect(load, []);

  const run = async () => {
    setErr('');
    try {
      const { version, platform } = api.getRunContext();
      const r = await api.retest(version, platform);
      setMsg(`复测对比：base=${r.base_round} cur=${r.cur_round} delta_total=${r.delta_total}`); load();
    }
    catch (e) { setErr(String(e)); }
  };
  const del = async (cid: string) => { setErr(''); try { await api.delComparison(cid); load(); } catch (e) { setErr(String(e)); } };
  const canRun = role === 'admin' || role === 'operator';
  const canDelete = role === 'admin';

  return (
    <div>
      <h1 className="page-title">复测对比</h1>
      {err && <div className="error">{err}</div>}
      {msg && <div className="card">{msg}</div>}
      {canRun && <div className="toolbar"><button className="btn btn-primary" onClick={run}>运行复测对比</button></div>}
      {comps.length === 0 ? <div className="empty">暂无对比</div> : (
        <table><thead><tr><th>base→cur</th><th>Δ总分</th><th>Δ提及率</th><th>区间判定</th><th>操作</th></tr></thead>
          <tbody>{comps.map((c, i) => (
            <tr key={i}><td>{c.base_round} → {c.cur_round}</td>
              <td>{c.delta_total === null ? '—' : (c.delta_total >= 0 ? '↑' : '↓') + Math.abs(c.delta_total)}</td>
              <td>{c.delta_mention === null ? '—' : c.delta_mention}</td>
              <td>{c.change_label || '—'}</td>
              <td>{canDelete && c.comparison_id && <button className="btn" onClick={() => del(c.comparison_id!)}>删除</button>}</td></tr>))}
          </tbody></table>
      )}
    </div>
  );
}