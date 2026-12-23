import { useEffect, useState } from 'react';
import { api, type Draft } from '../api';

interface Rec { record_id: string; draft_id: string; channel: string; published_url: string; owner: string }

const EMPTY = { draft_id: '', channel: '', published_url: '', owner: '' };
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

export default function Publish() {
  const [form, setForm] = useState(EMPTY);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [list, setList] = useState<Rec[]>([]);
  const [drafts, setDrafts] = useState<Draft[]>([]);

  const load = () => {
    api.publishList().then(setList).catch((e) => setErr(errText(e)));
    api.drafts().then(setDrafts).catch((e) => setErr(errText(e)));
  };
  useEffect(load, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setMsg('');
    try { await api.publish(form); setMsg('登记好了'); setForm(EMPTY); load(); }
    catch (e) { setErr(errText(e)); }
  };
  const del = async (id: string) => { setErr(''); try { await api.delPublish(id); load(); } catch (e) { setErr(errText(e)); } };
  const title = (id: string) => drafts.find((d) => d.draft_id === id)?.title || id;
  const ready = drafts.filter((d) => d.publishable);

  return (
    <div>
      <h1 className="page-title">投放登记</h1>
      <div className="page-sub">内容发出去以后在这里记一笔，系统不会自动发布。两项审核都通过的内容才能登记。</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      <form className="toolbar" onSubmit={submit}>
        <select aria-label="内容" required style={{ maxWidth: 320 }} value={form.draft_id} onChange={(e) => setForm({ ...form, draft_id: e.target.value })}>
          <option value="">{ready.length ? '选择内容' : '还没有审核通过的内容'}</option>
          {ready.map((d) => <option key={d.draft_id} value={d.draft_id}>{d.title}</option>)}
        </select>
        <input aria-label="渠道" required placeholder="发在哪里，例如官网" value={form.channel} onChange={(e) => setForm({ ...form, channel: e.target.value })} />
        <input aria-label="网址" required type="url" placeholder="发布后的网址，https://…" style={{ minWidth: 220 }} value={form.published_url} onChange={(e) => setForm({ ...form, published_url: e.target.value })} />
        <input aria-label="负责人" required placeholder="负责人" value={form.owner} onChange={(e) => setForm({ ...form, owner: e.target.value })} />
        <button className="btn btn-primary">登记</button>
      </form>
      <h2>登记记录</h2>
      {list.length === 0 ? <div className="empty">还没有登记过</div> : (
        <table><thead><tr><th>内容</th><th>发在哪里</th><th>网址</th><th>负责人</th><th /></tr></thead>
          <tbody>{list.map((r) => (
            <tr key={r.record_id}>
              <td>{title(r.draft_id)}</td><td>{r.channel}</td>
              <td className="muted" style={{ overflowWrap: 'anywhere' }}>{r.published_url}</td><td>{r.owner}</td>
              <td style={{ textAlign: 'right' }}><button className="btn" onClick={() => del(r.record_id)}>删除</button></td>
            </tr>))}
          </tbody></table>
      )}
    </div>
  );
}
