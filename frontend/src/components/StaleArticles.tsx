import { useEffect, useState } from 'react';
import { api, isWeb, type StaleArticle } from '../api';
import type { Focus, PageKey } from '../App';
import { errText } from './ui';

/** 资料变了、可能要改的旧文章。没有时什么都不显示。 */
export default function StaleArticles({ canSend, onNavigate }: { canSend: boolean; onNavigate: (page: PageKey, focus?: Focus) => void }) {
  const [rows, setRows] = useState<StaleArticle[]>([]);
  const [err, setErr] = useState('');
  const load = () => api.staleArticles().then((r) => setRows(r.rows));
  useEffect(() => { load().catch((e) => setErr(errText(e))); }, []);
  const seen = async (r: StaleArticle) => {
    if (!window.confirm(`「${r.title}」不用改？资料以后再变，还会提醒。`)) return;
    setErr(''); try { await api.staleSeen(r.record_id); await load(); } catch (e) { setErr(errText(e)); }
  };
  if (!rows.length) return err ? <div className="error">{err}</div> : null;
  return (
    <section className="dash-card">
      <header><div><h2>资料变了，这 {rows.length} 篇要看一看</h2>
        <p className="muted">文章已经在网上，里面引用的资料后来变了。要改的：改稿、重新审、再发布，官网上会改原来那一篇。</p></div></header>
      {err && <div className="error">{err}</div>}
      {rows.map((r) => (
        <div key={r.record_id} className="note-box">
          <b>{isWeb(r.url) ? <a href={r.url} target="_blank" rel="noreferrer">{r.title}</a> : r.title}</b>　<span className="muted">{r.channel}，发的是第 {r.rev} 版{r.draft_rev > r.rev && `，稿子已经改到第 ${r.draft_rev} 版，还没有发`}</span>
          {r.changes.map((c) => <div key={c.fact_id} className="fact-diff"><span className="muted">{c.why}</span>
            {c.was && <div><span className="muted">文章里：</span><del>{c.was}</del></div>}
            {c.now && c.now !== c.was && <div><span className="muted">现在是：</span><ins>{c.now}</ins></div>}</div>)}
          {canSend && <div className="row-acts" style={{ marginTop: 8 }}>
            {r.draft_id && <button className="btn btn-primary" onClick={() => (r.hub ? onNavigate('hubs') : onNavigate('content', { draft_id: r.draft_id! }))}>去改稿</button>}
            <button className="btn" onClick={() => seen(r)}>看过了，不用改</button></div>}
        </div>))}
    </section>
  );
}
