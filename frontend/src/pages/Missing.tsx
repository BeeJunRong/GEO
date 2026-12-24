import { useEffect, useState } from 'react';
import { api, getUser, type CheckRow } from '../api';
import type { PageKey } from '../App';
import Evidence from '../components/Evidence';
import { errText } from '../components/ui';

const STATE: Record<CheckRow['state'], [string, string]> = {
  have: ['有', 'badge-green'], wait: ['等确认', 'badge-amber'], asked: ['已记进下面的表', 'badge-blue'], none: ['没有', 'badge-red'],
};

/** 品牌资料 › 缺什么资料：通常要备齐的，和写稿、打分时发现缺的。 */
export default function Missing({ onNavigate }: { onNavigate: (page: PageKey) => void }) {
  const canAsk = ['admin', 'operator', 'fact_reviewer'].includes(getUser()?.role ?? '');
  const [rows, setRows] = useState<CheckRow[] | null>(null);
  const [version, setVersion] = useState(0);
  const [err, setErr] = useState('');
  const load = () => { api.checklist().then((r) => setRows(r.rows)).catch((e) => setErr(errText(e))); };
  useEffect(load, [version]);
  const none = rows?.filter((r) => r.state === 'none') ?? [];
  const ask = async () => { setErr(''); try { await api.askChecklist(none.map((r) => r.key)); setVersion((v) => v + 1); } catch (e) { setErr(errText(e)); } };
  return (
    <div>
      <h1 className="page-title">还缺客户哪些资料？</h1>
      <div className="page-sub">资料不够，稿子写不了，AI 说错了也查不出来。缺的合成一张表给客户填。</div>
      {err && <div className="error">{err}</div>}
      <section className="dash-card">
        <header><div><h2>通常要备齐的</h2><p className="muted">按关键词在知识库里找的，可能认错，看一眼右边找到的那条</p></div>
          {canAsk && none.length > 0 && <button className="btn btn-primary" onClick={ask}>把没有的 {none.length} 项记进下面的表</button>}</header>
        {!rows ? <div className="muted">正在读取…</div> : <ul className="checks">{rows.map((r) => (
          <li key={r.key}><span className={`badge ${STATE[r.state][1]}`}>{STATE[r.state][0]}{r.count > 1 && ` ${r.count} 条`}</span>
            <strong>{r.need}<small className="muted">{r.why}</small></strong>
            {r.example && <button className="link" onClick={() => onNavigate('facts')}>{r.example}</button>}</li>))}</ul>}
      </section>
      <Evidence refresh={version} onRewrite={() => setVersion((v) => v + 1)} />
    </div>
  );
}
