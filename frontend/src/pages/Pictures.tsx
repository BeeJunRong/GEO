import { useEffect, useRef, useState } from 'react';
import { api, getUser, type Picture } from '../api';
import Pic from '../components/Pic';
import { errText } from '../components/ui';

/** 品牌资料 › 图片库：写稿时按说明从这里挑配图。 */
export default function Pictures() {
  const canEdit = ['admin', 'operator', 'editor'].includes(getUser()?.role ?? '');
  const [rows, setRows] = useState<Picture[] | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [note, setNote] = useState('');
  const [edit, setEdit] = useState<{ id: string; note: string } | null>(null);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const load = () => api.pictures().then((r) => setRows(r.rows));
  useEffect(() => { load().catch((e) => setErr(errText(e))); }, []);

  const act = async (fn: () => Promise<unknown>, done: string) => {
    setErr(''); setMsg(''); setBusy(true);
    try { await fn(); await load(); setMsg(done); return true; } catch (e) { setErr(errText(e)); return false; } finally { setBusy(false); }
  };
  const upload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (file && await act(() => api.addPicture(file, note), '已经加进图片库')) { setFile(null); setNote(''); if (input.current) input.current.value = ''; }
  };
  const save = async () => { if (edit && await act(() => api.editPicture(edit.id, edit.note), '说明改好了。已经放进稿子里的还是原来那句')) setEdit(null); };
  const del = (p: Picture) => {
    if (window.confirm(`删除「${p.note}」？用了这张图、还没发出去的稿会停下来，等换掉它再发。可以到回收站恢复。`)) act(() => api.delPicture(p.picture_id), '已删除');
  };

  return (
    <div>
      <h1 className="page-title">有哪些图可以配？</h1>
      <div className="page-sub">写稿时，系统按说明挑合适的图放进正文。没有合适的就不放。</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      {canEdit && <form className="toolbar" onSubmit={upload}>
        <input ref={input} aria-label="图片" type="file" required accept="image/jpeg,image/png,image/webp" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        <input aria-label="说明" required maxLength={100} placeholder="说明：图里是什么，例如「滚刷的近照」" style={{ flex: 1, minWidth: 240 }} value={note} onChange={(e) => setNote(e.target.value)} />
        <button className="btn btn-primary" disabled={busy}>上传</button>
      </form>}
      {canEdit && <p className="muted">JPG、PNG、WebP，10 MB 以内。只传有权使用的图。系统会自动缩小，并去掉照片里记的拍摄地点。说明会跟着图发出去，按图里真有的写。</p>}
      {!rows ? !err && <div className="empty">正在读取…</div> : !rows.length ? <div className="empty">还没有图片</div> : (
        <div className="pics">{rows.map((p) => (
          <figure key={p.picture_id}><Pic id={p.picture_id} note={p.note} />
            {edit?.id === p.picture_id ? <>
              <input aria-label="新的说明" maxLength={100} value={edit.note} onChange={(e) => setEdit({ ...edit, note: e.target.value })} />
              <div className="row-acts"><button className="btn btn-primary" disabled={busy} onClick={save}>保存</button><button className="btn" onClick={() => setEdit(null)}>取消</button></div>
            </> : <>
              <figcaption>{p.note}</figcaption>
              {canEdit && <div className="row-acts"><button className="btn" onClick={() => setEdit({ id: p.picture_id, note: p.note })}>改说明</button>
                <button className="btn" disabled={busy} onClick={() => del(p)}>删除</button></div>}
            </>}
          </figure>))}</div>)}
    </div>
  );
}
