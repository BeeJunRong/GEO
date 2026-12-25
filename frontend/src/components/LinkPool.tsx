import { useEffect, useState } from 'react';
import { api, fmtTime, type PoolLink } from '../api';

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const STATE: Record<PoolLink['state'], [string, string]> = { ok: ['打得开', 'badge-green'], unsure: ['没查清', 'badge-gray'], dead: ['打不开', 'badge-red'] };
const EMPTY = { url: '', title: '', words: '' };
const split = (words: string) => words.split(/[,，、;；\s]+/).filter(Boolean);

/** 链接库：发官网文章时，「相关阅读」从这里选。docs/29 §12。 */
export default function LinkPool() {
  const [links, setLinks] = useState<PoolLink[] | null>(null);
  const [form, setForm] = useState(EMPTY);
  const [editing, setEditing] = useState<PoolLink | null>(null);
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState('');
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const load = async () => setLinks((await api.links()).links);
  useEffect(() => { load().catch((e) => setErr(errText(e))); }, []);

  const act = async (key: string, fn: () => Promise<string | void>) => {
    setErr(''); setMsg(''); setBusy(key);
    try { setMsg((await fn()) || ''); await load(); return true; } catch (e) { setErr(errText(e)); return false; } finally { setBusy(''); }
  };
  const close = () => { setAdding(false); setEditing(null); setForm(EMPTY); setErr(''); };
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const done = await act('save', async () => {
      if (editing) await api.editLink(editing.link_id, { title: form.title, keywords: split(form.words) });
      else await api.addLink({ url: form.url, title: form.title, keywords: split(form.words) });
    });
    if (done) close();
  };
  const collect = () => act('collect', async () => {
    const { added } = await api.collectLinks();
    return added ? `收进来 ${added} 条，记得补上关键词` : '没有新的。先到「优化 › 官网」查一遍，或者先往官网发文章';
  });

  return <>
    <h2>链接库</h2>
    <p className="muted">往官网发文章时，可以从这里选几条附在正文后面，当「相关阅读」。填了关键词，发的时候会把对得上的排在前面。</p>
    {err && !adding && !editing && <div className="error">{err}</div>}
    {msg && <div className="ok">{msg}</div>}
    <div className="toolbar">
      <button className="btn" onClick={() => setAdding(true)}>加一条</button>
      <button className="btn" disabled={!!busy} onClick={collect}>{busy === 'collect' ? '正在收集…' : '收集官网上的文章和页面'}</button>
    </div>
    {(adding || editing) && <div className="modal-mask" onClick={close}>
      <form className="modal fact-edit" onClick={(e) => e.stopPropagation()} onSubmit={save}>
        <div className="modal-head">{editing ? '改链接' : '加一条链接'}</div>
        {err && <div className="error">{err}</div>}
        {!editing && <label>网址<input required type="url" placeholder="https://…" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} /></label>}
        <label>标题，读者看到的就是它<input required maxLength={200} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
        <label>关键词，用逗号隔开<input placeholder="例如：水杯，喝水" value={form.words} onChange={(e) => setForm({ ...form, words: e.target.value })} /></label>
        <div className="row-acts"><button className="btn btn-primary" disabled={!!busy}>{busy === 'save' ? '正在查能不能打开…' : '保存'}</button>
          <button type="button" className="btn" onClick={close}>取消</button></div>
      </form>
    </div>}
    {links && (links.length === 0 ? <div className="empty">还没有链接</div> : (
      <div className="table-scroll"><table><thead><tr><th>链接</th><th>关键词</th><th>能不能打开</th><th /></tr></thead>
        <tbody>{links.map((x) => (
          <tr key={x.link_id}>
            <td>{x.title}{!x.enabled && <span className="badge badge-gray" style={{ marginLeft: 8 }}>停用</span>}
              <div className="muted" style={{ overflowWrap: 'anywhere' }}><a href={x.url} target="_blank" rel="noopener noreferrer">{x.url}</a></div></td>
            <td>{x.keywords.length ? x.keywords.join('、') : <span className="muted">没填</span>}</td>
            <td><span className={`badge ${STATE[x.state][1]}`}>{STATE[x.state][0]}</span>
              <div className="muted">{x.why}{x.checked_at && ` ${fmtTime(x.checked_at)}`}</div></td>
            <td><div className="row-acts">
              <button className="btn" onClick={() => { setEditing(x); setForm({ url: x.url, title: x.title, words: x.keywords.join('，') }); setErr(''); }}>改</button>
              <button className="btn" disabled={!!busy} onClick={() => act(x.link_id, async () => { await api.checkLink(x.link_id); })}>{busy === x.link_id ? '正在查…' : '再查'}</button>
              <button className="btn" disabled={!!busy} onClick={() => act('on', async () => { await api.editLink(x.link_id, { enabled: !x.enabled }); })}>{x.enabled ? '停用' : '启用'}</button>
              <button className="btn" disabled={!!busy} onClick={() => act('del', async () => { await api.delLink(x.link_id); })}>删除</button>
            </div></td>
          </tr>))}</tbody></table></div>))}
  </>;
}
