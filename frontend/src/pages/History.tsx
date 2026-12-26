import { useEffect, useState } from 'react';
import { api, fmtTime, type AuditPage } from '../api';
import { errText } from '../components/ui';

const NONE = { who: '', group: '', since: '', until: '', page: 1 };

/** 设置 › 操作日志：谁在什么时候做了什么。只能看。 */
export default function History() {
  const [f, setF] = useState(NONE);
  const [data, setData] = useState<AuditPage | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => {
    let live = true;
    setErr('');
    api.audit(f).then((d) => { if (live) setData(d); }).catch((e) => { if (live) setErr(errText(e)); });
    return () => { live = false; };
  }, [f]);
  const set = (part: Partial<typeof NONE>) => setF({ ...f, page: 1, ...part });
  return (
    <div>
      <h1 className="page-title">谁在什么时候做了什么？</h1>
      <div className="page-sub">所有品牌的操作都在这里，只能看，改不了也删不掉。「系统」是后台自动做的。</div>
      {err && <div className="error">{err}</div>}
      <div className="toolbar">
        <select aria-label="谁" value={f.who} onChange={(e) => set({ who: e.target.value })}>
          <option value="">所有人</option><option value="系统">系统</option>{data?.people.map((p) => <option key={p} value={p}>{p}</option>)}</select>
        <select aria-label="哪一类" value={f.group} onChange={(e) => set({ group: e.target.value })}>
          <option value="">所有操作</option>{data?.groups.map((g) => <option key={g}>{g}</option>)}</select>
        <input type="date" aria-label="从哪天" value={f.since} onChange={(e) => set({ since: e.target.value })} />
        <span className="muted">到</span>
        <input type="date" aria-label="到哪天" value={f.until} onChange={(e) => set({ until: e.target.value })} />
        {JSON.stringify(f) !== JSON.stringify(NONE) && <button className="btn" onClick={() => setF(NONE)}>清空条件</button>}
      </div>
      {data && !data.rows.length && <div className="empty">没有符合条件的记录</div>}
      {data && data.rows.length > 0 && <div className="table-scroll"><table>
        <thead><tr><th>时间</th><th>谁</th><th>做了什么</th><th>对象</th><th>细节</th></tr></thead>
        <tbody>{data.rows.map((r, i) => (
          <tr key={`${r.at}${i}`}><td className="muted" style={{ whiteSpace: 'nowrap' }}>{fmtTime(r.at)}</td><td>{r.who}</td><td>{r.what}</td>
            <td className="muted">{r.target}</td>
            <td>{Object.keys(r.detail).length > 0 && <details><summary>查看</summary><dl className="audit-detail">{Object.entries(r.detail).map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl></details>}</td></tr>))}</tbody>
      </table></div>}
      {data && (f.page > 1 || data.more) && <div className="toolbar" style={{ marginTop: 14 }}>
        <button className="btn" disabled={f.page === 1} onClick={() => setF({ ...f, page: f.page - 1 })}>上一页</button>
        <span className="muted">第 {f.page} 页</span>
        <button className="btn" disabled={!data.more} onClick={() => setF({ ...f, page: f.page + 1 })}>下一页</button></div>}
    </div>
  );
}
