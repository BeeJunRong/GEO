import { useEffect, useState } from 'react';
import { api, getProduct, getUser, type Brand as BrandInfo } from '../api';
import type { PageKey } from '../App';
import { errText } from '../components/ui';

const list = (s: string) => s.split(/[,，、\n]+/).map((x) => x.trim()).filter(Boolean);
const join = (a?: string[]) => (a ?? []).join('、');

/** 品牌资料 › 品牌：怎么认出我们，写稿时怎么说话。 */
export default function Brand({ onNavigate, onSaved }: { onNavigate: (page: PageKey) => void; onSaved: () => void }) {
  const role = getUser()?.role ?? '';
  const isAdmin = role === 'admin', canVoice = isAdmin || role === 'operator' || role === 'editor';
  const [b, setB] = useState<BrandInfo | null>(null);
  const [f, setF] = useState({ name: '', category: '', names: '', aliases: '', exclude: '' });
  const [v, setV] = useState({ style: '', avoid: '' });
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const load = () => api.products().then((ps: BrandInfo[]) => {
    const p = ps.find((x) => x.product_id === getProduct());
    if (!p) return;
    setB(p);
    setF({ name: p.name, category: p.category === '其他' ? '' : p.category ?? '', names: join(p.match?.names), aliases: join(p.match?.aliases), exclude: join(p.match?.exclude) });
    setV({ style: p.voice?.style ?? '', avoid: join(p.voice?.avoid) });
  });
  useEffect(() => { load().catch((e) => setErr(errText(e))); }, []);
  const run = (fn: () => Promise<unknown>, done: string, names = false) => async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setMsg('');
    try { await fn(); await load(); setMsg(done); if (names) onSaved(); } catch (x) { setErr(errText(x)); }
  };
  const saveNames = run(() => api.updateProduct(getProduct(), {
    name: f.name.trim(), category: f.category.trim() || '其他', match: { names: list(f.names), aliases: list(f.aliases), exclude: list(f.exclude) } }), '保存了。写法变了，题目是不是带品牌名会跟着重算。', true);
  const saveVoice = run(() => api.saveVoice(getProduct(), v.style, list(v.avoid)), '保存了，下一篇稿开始照这个写。');
  return (
    <div>
      <h1 className="page-title">我们是谁，怎么说话？</h1>
      <div className="page-sub">AI 回答里写了哪些字算提到我们，写稿时用什么口气，都看这里。</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      {!b ? !err && <div className="empty">正在读取…</div> : <>
        <section className="dash-card"><header><div><h2>怎么认出我们</h2>{!isAdmin && <p className="muted">只有管理员能改</p>}</div></header>
          <form className="form-col" onSubmit={saveNames}><fieldset disabled={!isAdmin}>
            <label>名称<input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
            <label>品类<input placeholder="例如 扫地机器人、扫地机" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })} /><small className="muted">AI 出题要用，没填不能出题。有几种叫法都写上。</small></label>
            <label>品牌名<input value={f.names} onChange={(e) => setF({ ...f, names: e.target.value })} /></label>
            <label>别的写法<input placeholder="例如英文名，不用区分大小写" value={f.aliases} onChange={(e) => setF({ ...f, aliases: e.target.value })} /></label>
            <label>碰巧同名的词<input placeholder="出现这些词不算提到我们" value={f.exclude} onChange={(e) => setF({ ...f, exclude: e.target.value })} /></label>
            {isAdmin && <div><button className="btn btn-primary">保存</button></div>}
          </fieldset></form></section>
        <section className="dash-card"><header><div><h2>写稿时怎么说话</h2><p className="muted">事实和广告法的规矩不变，这里只管口气</p></div></header>
          <form className="form-col" onSubmit={saveVoice}><fieldset disabled={!canVoice}>
            <label>口气<textarea rows={3} maxLength={300} placeholder="例如：像懂行的朋友在讲，句子短，不用网络流行语" value={v.style} onChange={(e) => setV({ ...v, style: e.target.value })} /></label>
            <label>不让用的词<input placeholder="多个用、分隔" value={v.avoid} onChange={(e) => setV({ ...v, avoid: e.target.value })} /><small className="muted">稿子里写了这些词，就算没写成。</small></label>
            {canVoice && <div><button className="btn btn-primary">保存</button></div>}
          </fieldset></form></section>
        <section className="dash-card"><header><div><h2>官网和竞品</h2><p className="muted">用来认出 AI 引用的是谁的网站</p></div>
          <button className="btn" onClick={() => onNavigate('rivals')}>去看竞品</button></header>
          <p>我们的官网：{b.domains?.length ? join(b.domains) : <span className="muted">还没填</span>}</p>
          <p>竞品：{b.rivals?.length ? b.rivals.map((r) => r.name).join('、') : <span className="muted">还没填</span>}</p></section>
      </>}
    </div>
  );
}
