import { useState } from 'react';
import { api, type OutsideResult } from '../api';
import { Drawer, errText } from './ui';

/** 检查写手、媒体、达人交来的稿。只看不存。 */
export default function OutsideCheck({ onClose }: { onClose: () => void }) {
  const [title, setTitle] = useState('');
  const [text, setText] = useState('');
  const [r, setR] = useState<OutsideResult | null>(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const go = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setR(null); setBusy(true);
    try { setR(await api.checkOutside(title, text)); } catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  };
  return (
    <Drawer title="检查别人写的稿" onClose={onClose}>
      <p className="muted">写手、媒体或达人交来的稿，发之前贴进来过一遍。只检查，不保存。</p>
      <form className="form-col" onSubmit={go}>
        <label>标题<input maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} /></label>
        <label>正文<textarea required rows={12} maxLength={20000} value={text} onChange={(e) => setText(e.target.value)} /></label>
        <div><button className="btn btn-primary" disabled={busy}>{busy ? '正在检查…' : '检查'}</button></div>
      </form>
      {err && <div className="error">{err}</div>}
      {r && <>
        <h3>和资料对不上的{r.wrong.length > 0 && `（${r.wrong.length} 处）`}</h3>
        {!r.wrong.length && <p className="muted">没有发现。用了知识库里 {r.facts} 条已确认的资料来核对，资料里没有的查不出来。</p>}
        {r.wrong.map((w, i) => <div key={i} className="note-box">稿子说：{w.said}<div className="muted">资料是：{w.fact}</div></div>)}
        <h3>别的毛病</h3>
        {!r.problems.length && <p className="muted">没有发现。</p>}
        {r.problems.map((p) => <div key={p} className="note-box">{p}</div>)}
        <p className="muted">稿子里提到我们 {r.mentions} 次。这是按规则找的，通过了也要有人读一遍。</p>
      </>}
    </Drawer>
  );
}
