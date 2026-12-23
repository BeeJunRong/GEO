import { useEffect, useState } from 'react';
import { api, fmtTime, type OpenKey } from '../api';
import CopyField from './CopyField';
import { errText } from './ui';

/** 对外接口：给客户或自己的别的系统取数。钥匙只能读当前这个品牌。只有管理员看得到。docs/31 §6.4。 */
export default function OpenKeys() {
  const [list, setList] = useState<OpenKey[]>([]);
  const [name, setName] = useState('');
  const [token, setToken] = useState('');
  const [err, setErr] = useState('');
  const load = () => { api.openKeys().then(setList).catch((e) => setErr(errText(e))); };
  useEffect(load, []);
  const act = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); load(); } catch (e) { setErr(errText(e)); } };
  const add = (e: React.FormEvent) => { e.preventDefault(); act(async () => { setToken((await api.addOpenKey(name)).token); setName(''); }); };
  const at = `${window.location.origin}/api/open/v1/`;
  return (
    <section className="dash-card machines">
      <header><div><h2>对外接口</h2><p className="muted">让别的系统来取当前这个品牌的数：可见度、审核过的报告、发出去的文章。只能看，不能改。</p></div></header>
      {err && <div className="error">{err}</div>}
      <ul>{list.map((k) => (
        <li key={k.key_id}>
          <strong>{k.name}</strong><span />
          <small className="muted">{k.last_used ? `最近用过 ${fmtTime(k.last_used)}` : '还没有用过'}</small>
          <button className="btn" onClick={() => { if (window.confirm(`停用「${k.name}」？用它取数的系统马上取不到了。`)) act(() => api.stopOpenKey(k.key_id)); }}>停用</button>
        </li>))}</ul>
      {token && <div className="note-box"><b>这把钥匙只显示这一次</b>
        <CopyField name="钥匙" text={token} rows={2} note="" />
        <p className="muted">访问 {at}visibility、reports 或 articles，请求头带上 Authorization: Bearer 钥匙。每分钟最多 60 次。钥匙等于密码，不要发到群里。</p>
        <button className="btn" onClick={() => setToken('')}>记好了</button></div>}
      <form className="set-row" style={{ margin: 0 }} onSubmit={add}>
        <input required maxLength={40} aria-label="这把钥匙给谁用" placeholder="给谁用，比如：客户的报表" value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn">建一把钥匙</button>
      </form>
    </section>
  );
}
