import { useEffect, useState } from 'react';
import { api, fmtTime, type Machine } from '../api';
import CopyField from './CopyField';
import { errText } from './ui';

/** 采集机：一台有浏览器、登录好豆包的电脑。只有管理员看得到。 */
export default function Machines() {
  const [list, setList] = useState<Machine[] | null>(null);
  const [name, setName] = useState('');
  const [token, setToken] = useState('');
  const [err, setErr] = useState('');
  const load = () => { api.machines().then(setList).catch((e) => setErr(errText(e))); };
  useEffect(load, []);
  const act = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); load(); } catch (e) { setErr(errText(e)); } };
  const add = (e: React.FormEvent) => { e.preventDefault(); act(async () => { setToken((await api.addMachine(name)).token); setName(''); }); };
  return (
    <section className="dash-card machines">
      <header><div><h2>采集机</h2><p className="muted">豆包没有合适的接口，要用浏览器问。找一台一直开着的电脑，登录好豆包，运行采集程序就行。登录状态留在那台电脑上，不会传过来。</p></div></header>
      {err && <div className="error">{err}</div>}
      <ul>{(list ?? []).map((m) => (
        <li key={m.machine_id}>
          <strong>{m.name}</strong>
          <span className={`badge ${m.online ? 'badge-green' : 'badge-gray'}`}>{m.online ? '连着' : m.last_seen ? '断开了' : '还没有连过'}</span>
          <small className="muted">{m.last_seen ? `最近一次 ${fmtTime(m.last_seen)}` : ''}</small>
          <button className="btn" onClick={() => { if (window.confirm(`停用「${m.name}」？它的钥匙马上不能用，要用得重新登记。`)) act(() => api.stopMachine(m.machine_id)); }}>停用</button>
        </li>))}</ul>
      {token && <div className="note-box"><b>这台采集机的钥匙，只显示这一次</b>
        <CopyField name="钥匙" text={token} rows={2} note="" />
        <p className="muted">在那台电脑的 collector.env 里写 GEO_SERVER 和 GEO_MACHINE_TOKEN 两行，再运行 tools/run_collector.py。钥匙等于密码，不要发到群里。</p>
        <button className="btn" onClick={() => setToken('')}>记好了</button></div>}
      <form className="set-row" style={{ margin: 0 }} onSubmit={add}>
        <input required maxLength={40} aria-label="给采集机起个名字" placeholder="起个名字，比如：前台那台" value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn">登记一台</button>
      </form>
    </section>
  );
}
