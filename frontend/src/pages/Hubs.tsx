import { useEffect, useState } from 'react';
import { api, fmtTime, getUser, isWeb, type Hub, type HubBoard } from '../api';
import type { Focus, PageKey } from '../App';
import { errText } from '../components/ui';

const EVERY: [number, string][] = [[30, '30 天'], [60, '60 天'], [90, '90 天'], [0, '不提醒']];

/** 写开头、挑文章、排先后。 */
function Edit({ hub, board, onClose, onSaved }: { hub: Hub | null; board: HubBoard; onClose: () => void; onSaved: (msg: string) => void }) {
  const [f, setF] = useState({ title: hub?.title ?? '', summary: hub?.summary ?? '', body: hub?.body_paragraphs.join('\n\n') ?? '', every: hub?.every ?? 30 });
  const known = new Map(board.articles.map((a) => [a.record_id, a]));
  const [ids, setIds] = useState<string[]>((hub?.items ?? []).map((x) => x.record_id).filter((id) => known.has(id)));
  const [find, setFind] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const move = (i: number) => setIds((o) => { const n = [...o]; [n[i - 1], n[i]] = [n[i], n[i - 1]]; return n; });
  const save = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setBusy(true);
    const text = { title: f.title, summary: f.summary, body_paragraphs: f.body.split(/\n\s*\n/), record_ids: ids, every: f.every };
    try {
      if (!hub) { await api.addHub(text); onSaved('建好了。先到「优化 › 稿件」审核，两个人都通过以后到「优化 › 发布」发到官网。'); }
      else {
        const { rev } = await api.editHub(hub.draft_id, { ...text, rev: hub.rev });
        onSaved(rev === hub.rev ? '已保存。' : '已保存。改过的要重新审核，再发布一次，网站上原来那一页就会更新。');
      }
    } catch (x) { setErr(errText(x)); setBusy(false); }
  };
  const rest = board.articles.filter((a) => !ids.includes(a.record_id) && a.title.includes(find.trim()));
  return (
    <div className="modal-mask"><form className="modal modal-wide fact-edit" onSubmit={save}>
      <div className="modal-head">{hub ? '改专题' : '建一个专题'}</div>
      {err && <div className="error">{err}</div>}
      <label>标题<input required maxLength={100} placeholder="例如：水杯怎么选" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></label>
      <label>摘要，搜索结果里会显示<textarea rows={2} maxLength={500} value={f.summary} onChange={(e) => setF({ ...f, summary: e.target.value })} /></label>
      <label>开头，先把这个主题最要紧的结论说清楚（两段之间空一行，数字要在已确认的事实里）
        <textarea required rows={6} value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} /></label>
      <fieldset className="hub-items"><legend>收进来的文章，按这个顺序排（{board.fewest} 到 {board.most} 篇，现在 {ids.length} 篇）</legend>
        {!ids.length && <span className="muted">还没有选，从下面挑</span>}
        {ids.map((id, i) => <div key={id}><span>{i + 1}. {known.get(id)!.title}</span><span className="row-acts">
          <button type="button" className="btn" disabled={!i} onClick={() => move(i)}>上移</button>
          <button type="button" className="btn" onClick={() => setIds(ids.filter((x) => x !== id))}>拿掉</button></span></div>)}
      </fieldset>
      <fieldset className="hub-items"><legend>发在官网上的其他文章</legend>
        {board.articles.length > 8 && <input type="search" placeholder="找文章" aria-label="找文章" value={find} onChange={(e) => setFind(e.target.value)} />}
        {!rest.length && <span className="muted">没有了</span>}
        {rest.map((a) => <div key={a.record_id}><span>{a.title}<small className="muted">　{fmtTime(a.published_at)}</small></span>
          <button type="button" className="btn" disabled={ids.length >= board.most} onClick={() => setIds([...ids, a.record_id])}>放进来</button></div>)}
      </fieldset>
      <label>多久提醒看一次<select value={f.every} onChange={(e) => setF({ ...f, every: Number(e.target.value) })}>{EVERY.map(([n, t]) => <option key={n} value={n}>{t}</option>)}</select></label>
      <div className="row-acts"><button className="btn btn-primary" disabled={busy || ids.length < board.fewest}>{busy ? '正在保存…' : '保存'}</button>
        <button type="button" className="btn" disabled={busy} onClick={onClose}>取消</button></div>
    </form></div>
  );
}

/** 优化 › 专题：官网上讲同一件事的文章收成一页，隔一阵看一看。docs/29 §14。 */
export default function Hubs({ onNavigate }: { onNavigate: (p: PageKey, focus?: Focus) => void }) {
  const canWrite = ['admin', 'editor'].includes(getUser()?.role ?? '');
  const [board, setBoard] = useState<HubBoard | null>(null);
  const [edit, setEdit] = useState<Hub | 'new' | null>(null);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const load = () => api.hubs().then(setBoard).catch((e) => setErr(errText(e)));
  useEffect(() => { load(); }, []);
  const act = async (fn: () => Promise<unknown>) => { setErr(''); setMsg(''); try { await fn(); await load(); } catch (e) { setErr(errText(e)); } };
  const drop = (h: Hub) => { if (window.confirm(`删掉专题「${h.title}」？${h.published.length ? '网站上的那一页不会跟着删，要到网站后台处理。' : ''}`)) act(() => api.delDraft(h.draft_id)); };
  const state = (h: Hub): [string, string] => {
    const live = h.published.some((p) => p.rev === h.rev);
    return live ? ['已发布', 'badge-green'] : h.block ? ['等审核', 'badge-amber'] : [h.published.length ? '改过，等发布' : '可以发布', 'badge-blue'];
  };
  const enough = !!board && board.articles.length >= board.fewest;
  return (
    <div>
      <h1 className="page-title">讲同一件事的文章，收在一起了吗？</h1>
      <div className="page-sub">把官网上同一主题的文章收成一页：开头先给结论，下面列出每篇。以后有新文章，更新的还是这一页。</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      {!board ? !err && <div className="muted">正在读取…</div> : <>
        {canWrite && <div className="toolbar"><button className="btn btn-primary" disabled={!enough} onClick={() => { setMsg(''); setErr(''); setEdit('new'); }}>建一个专题</button>
          {!enough && <span className="muted">官网上至少要有 {board.fewest} 篇发出去的文章，现在 {board.articles.length} 篇</span>}</div>}
        {!board.hubs.length ? <div className="empty">还没有专题</div> : board.hubs.map((h) => (
          <section key={h.draft_id} className="dash-card hub">
            <header><div><h2>{h.title} <span className={`badge ${state(h)[1]}`}>{state(h)[0]}</span>{h.due && <span className="badge badge-amber">该看一看了</span>}</h2>
              <p className="muted">收了 {h.items.length} 篇，{fmtTime(h.checked_at)} 看过，{h.every ? `每 ${h.every} 天提醒一次` : '不提醒'}</p></div>
              {canWrite && <div className="row-acts">
                <button className="btn" onClick={() => { setMsg(''); setErr(''); setEdit(h); }}>改</button>
                {(h.due || h.news.length > 0) && <button className="btn" onClick={() => act(() => api.hubSeen(h.draft_id))}>看过了，不用改</button>}
                <button className="btn" onClick={() => drop(h)}>删除</button></div>}</header>
            {h.news.map((n) => <div key={n} className="warn">{n}</div>)}
            {h.block ? <p>{h.block}。{canWrite && <button className="link" onClick={() => onNavigate('content', { draft_id: h.draft_id })}>去审核</button>}</p>
              : !h.published.some((p) => p.rev === h.rev) && <p>审过了，还没发到网站上。<button className="link" onClick={() => onNavigate('publish')}>去发布</button></p>}
            {h.published.map((p) => <p key={p.url}>{isWeb(p.url) ? <a href={p.url} target="_blank" rel="noopener noreferrer">{p.url}</a> : p.url}{p.rev !== h.rev && <span className="muted">　网站上还是改之前的</span>}</p>)}
            <details><summary>收了哪 {h.items.length} 篇</summary><ol>{h.items.map((x) => <li key={x.record_id}>{x.title}</li>)}</ol></details>
          </section>))}
      </>}
      {board && edit && <Edit hub={edit === 'new' ? null : edit} board={board} onClose={() => setEdit(null)} onSaved={(m) => { setEdit(null); setMsg(m); load(); }} />}
    </div>
  );
}
