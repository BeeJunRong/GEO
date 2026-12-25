import { useEffect, useState } from 'react';
import { api, fmtTime, type Helper } from '../api';
import CopyField from './CopyField';

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** 连接浏览器助手：装在发文的人自己的 Chrome 里，替人把备稿填进平台的编辑器。docs/29 §13。 */
export default function BrowserHelper() {
  const [list, setList] = useState<Helper[]>([]);
  const [name, setName] = useState('');
  const [token, setToken] = useState('');
  const [err, setErr] = useState('');
  const load = () => { api.helpers().then(setList).catch((e) => setErr(errText(e))); };
  useEffect(load, []);
  const act = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); load(); } catch (e) { setErr(errText(e)); } };
  const add = (e: React.FormEvent) => { e.preventDefault(); act(async () => { setToken((await api.addHelper(name)).token); setName(''); }); };
  return (
    <section className="dash-card machines" style={{ maxWidth: 'none', margin: '18px 0' }}>
      <header><div><h2>浏览器助手</h2><p className="muted">装在你自己的 Chrome 里。打开知乎、头条号这些平台的编辑页，它把审过的标题和正文填进去；检查和点发布还是你来。不碰密码，不读登录信息。</p></div>
        <button className="btn" onClick={() => act(api.downloadHelper)}>下载助手</button></header>
      {err && <div className="error">{err}</div>}
      <details><summary>怎么装</summary><ol className="muted">
        <li>下载后解压，文件夹以后不要删。</li>
        <li>Chrome 地址栏输入 chrome://extensions，打开右上角的「开发者模式」，点「加载已解压的扩展程序」，选刚才的文件夹。</li>
        <li>在下面建一把钥匙，点工具栏上的「GEO 发稿助手」，填系统网址和钥匙。</li></ol></details>
      <ul>{list.map((h) => (
        <li key={h.helper_id}>
          <strong>{h.name}</strong><span />
          <small className="muted">{h.last_used ? `最近用过 ${fmtTime(h.last_used)}` : '还没有用过'}，{fmtTime(h.expires_at)} 到期</small>
          <button className="btn" onClick={() => { if (window.confirm(`停用「${h.name}」？那台电脑上的助手马上连不上了。`)) act(() => api.stopHelper(h.helper_id)); }}>停用</button>
        </li>))}</ul>
      {token && <div className="note-box"><b>这把钥匙只显示这一次</b>
        <CopyField name="系统网址" text={window.location.origin} rows={1} note="" />
        <CopyField name="钥匙" text={token} rows={2} note="" />
        <p className="muted">30 天后到期，到时重新建一把。钥匙等于你的发稿权限，不要给别人。</p>
        <button className="btn" onClick={() => setToken('')}>记好了</button></div>}
      <form className="set-row" style={{ margin: 0 }} onSubmit={add}>
        <input required maxLength={40} aria-label="装在哪台电脑上" placeholder="装在哪台电脑上，比如：办公室的电脑" value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn">连接浏览器助手</button>
      </form>
    </section>
  );
}
