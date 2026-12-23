import { useEffect, useState } from 'react';
import { api, type NotifyView } from '../api';
import { errText } from '../components/ui';

/** 设置 › 通知：发到哪个群，哪些事要发。 */
export default function Notify() {
  const [v, setV] = useState<NotifyView | null>(null);
  const [url, setUrl] = useState('');
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  useEffect(() => { api.notify().then(setV).catch((e) => setErr(errText(e))); }, []);
  const act = async (fn: () => Promise<unknown>, done: string) => { setErr(''); setMsg(''); try { await fn(); setMsg(done); } catch (e) { setErr(errText(e)); } };
  const save = (e: React.FormEvent) => { e.preventDefault(); act(async () => { setV(await api.saveNotify({ webhook_url: url })); setUrl(''); }, '保存好了，发一条试试'); };
  const test = () => act(async () => { if (!(await api.testNotify()).ok) throw new Error('没有发出去，请检查地址，或者群机器人的安全设置里有没有加关键词 GEO'); }, '发出去了，到群里看看');
  return (
    <div>
      <h1 className="page-title">有事怎么通知我们？</h1>
      <div className="page-sub">发到企业微信、飞书或钉钉的群。只写平台、轮次和件数，不写客户名、问题和回答。</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      {v && <div className="notify">
        <section className="dash-card">
          <header><div><h2>发到哪个群</h2><p className="muted">{v.group ? `现在发到${v.group}群` : '还没有填，什么都不会发'}</p></div>
            {v.group && <button className="btn" onClick={test}>发一条试试</button>}</header>
          {v.fixed ? <p className="muted">地址是在服务器的配置文件里填的，要改请找技术同事。</p> : <>
            <form className="set-row" style={{ margin: 0 }} onSubmit={save}>
              <input type="password" autoComplete="off" required aria-label="群机器人的地址" placeholder={v.group ? '换一个群，就填新的地址' : '群机器人的地址，https:// 开头'} value={url} onChange={(e) => setUrl(e.target.value)} />
              <button className="btn btn-primary">保存</button>
            </form>
            <p className="muted">在群设置里加一个「自定义机器人」，把它给的地址贴过来。安全设置选「关键词」，填 GEO。地址等于密码，保存后不再显示。</p>
            {v.group && <button className="link" onClick={() => { if (window.confirm('清空地址后，出了毛病也不会通知。确定吗？')) act(async () => setV(await api.saveNotify({ webhook_url: '' })), '清空了'); }}>清空地址</button>}
          </>}
        </section>
        <section className="dash-card">
          <header><div><h2>哪些事要发</h2><p className="muted">同一件事 30 分钟内只发一次</p></div></header>
          {v.kinds.map((k) => <label key={k.key} className="switch-row">
            <input type="checkbox" checked={k.on} onChange={(e) => act(async () => setV(await api.saveNotify({ on: { [k.key]: e.target.checked } })), '保存好了')} />
            <span><strong>{k.label}</strong><small className="muted">{k.when}</small></span></label>)}
          <p className="muted">出了毛病的一定会发，不能关：{v.always.join('、')}。</p>
        </section>
      </div>}
    </div>
  );
}
