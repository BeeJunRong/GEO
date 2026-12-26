import { useEffect, useState } from 'react';
import { api, type DraftImage, type Picture, type Placement } from '../api';
import Pic from './Pic';
import { errText } from './ui';

/** 给一篇稿换配图：从图片库里选，说放在第几段后面。 */
export default function DraftPictures({ images, paragraphs, busy, onSave, onClose }:
{ images: DraftImage[]; paragraphs: string[]; busy: boolean; onSave: (rows: Placement[]) => void; onClose: () => void }) {
  const [rows, setRows] = useState(images);
  const [lib, setLib] = useState<{ rows: Picture[]; per_article: number } | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => { api.pictures().then(setLib).catch((e) => setErr(errText(e))); }, []);
  const left = lib?.rows.filter((p) => !rows.some((r) => r.picture_id === p.picture_id)) ?? [];
  const full = rows.length >= (lib?.per_article ?? 0);
  return <>
    <h3>换配图</h3>
    {err && <div className="error">{err}</div>}
    {!lib ? !err && <div className="muted">正在读取…</div> : <>
      <div className="pics">
        {rows.map((r) => <figure key={r.picture_id}><Pic id={r.picture_id} note={r.note} /><figcaption>{r.note}</figcaption>
          <select aria-label={`「${r.note}」放在哪里`} value={r.after} onChange={(e) => setRows(rows.map((x) => (x === r ? { ...x, after: Number(e.target.value) } : x)))}>
            {paragraphs.map((p, i) => <option key={i} value={i + 1}>第 {i + 1} 段后面：{p.slice(0, 16)}</option>)}</select>
          <button className="btn" onClick={() => setRows(rows.filter((x) => x !== r))}>不放了</button></figure>)}
        {!rows.length && <div className="muted">现在没有配图</div>}
      </div>
      <h4>图片库里的</h4>
      {full && <div className="muted">一篇最多放 {lib.per_article} 张</div>}
      <div className="pics">
        {left.map((p) => <figure key={p.picture_id}><Pic id={p.picture_id} note={p.note} /><figcaption>{p.note}</figcaption>
          <button className="btn" disabled={full} onClick={() => setRows([...rows, { picture_id: p.picture_id, note: p.note, after: 1 }])}>放进来</button></figure>)}
        {!left.length && <div className="muted">{lib.rows.length ? '都放进来了' : '图片库是空的。到「品牌资料 › 图片库」上传'}</div>}
      </div>
    </>}
    <div className="toolbar" style={{ margin: '10px 0 0' }}>
      <button className="btn btn-primary" disabled={busy || !lib} onClick={() => onSave(rows.map(({ picture_id, after }) => ({ picture_id, after })))}>保存配图</button>
      <button className="btn" disabled={busy} onClick={onClose}>不改了</button>
      <span className="muted">换了图，两项审核要重新做。</span>
    </div>
  </>;
}
