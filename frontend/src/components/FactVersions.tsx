import { useEffect, useState } from 'react';
import { api, fmtTime, type FactVersion } from '../api';

/** 事实库的固定版本：存一份现在的内容，标注和考试都照着它来。 */
export default function FactVersions({ canSave, unreviewed, onMsg }: {
  canSave: boolean; unreviewed: number; onMsg: (msg: string) => void;
}) {
  const [versions, setVersions] = useState<FactVersion[]>([]);
  const [box, setBox] = useState<'' | 'save' | 'list'>('');
  const [open, setOpen] = useState<(FactVersion & { facts: any[] }) | null>(null);
  const [err, setErr] = useState('');
  const load = () => { api.factVersions().then(setVersions).catch((e) => setErr(e.message)); };
  useEffect(load, []);
  const close = () => { setBox(''); setOpen(null); setErr(''); };

  const save = async () => {
    setErr('');
    try {
      const r = await api.saveFactVersion();
      onMsg(`${r.reused ? '内容和上一版一样，仍用' : '已存成'}固定版本 ${r.version_id}，共 ${r.count} 条事实。${r.goldset_items ? `评测集 ${r.goldset_items} 题改用这一版。` : ''}`);
      close(); load();
    } catch (e) { setErr((e as Error).message); }
  };
  const show = async (id: string) => { setErr(''); try { setOpen(await api.factVersion(id)); } catch (e) { setErr((e as Error).message); } };

  const last = versions[0];
  return (
    <div className="toolbar">
      <span className="muted">{last ? `固定版本 ${last.version_id}：${last.count} 条，${fmtTime(last.created_at)} 由 ${last.created_by} 存` : '还没有固定版本。标注和考试都要照着固定版本来'}</span>
      {canSave && <button className="btn" onClick={() => setBox('save')}>存为固定版本</button>}
      {last && <button className="btn" onClick={() => setBox('list')}>查看各版本</button>}
      {box && (
        <div className="modal-mask" onClick={close}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">{box === 'save' ? '存为固定版本' : open ? `固定版本 ${open.version_id}` : '各固定版本'}</div>
            {err && <div className="error">{err}</div>}
            {box === 'save' && (
              <p>把现在已确认的事实原样存一份，以后不会再变。评测集的标注和考试会改用这一版。
                {unreviewed > 0 && <><br /><b>还有 {unreviewed} 条没审过，最好先逐条看完再存。</b></>}</p>
            )}
            {box === 'list' && !open && (
              <div className="fact-list">{versions.map((v) => (
                <div key={v.version_id} className="gold-claim">
                  <button className="src-toggle" onClick={() => show(v.version_id)}>{v.version_id}</button>
                  <span className="muted">{v.count} 条，{fmtTime(v.created_at)} 由 {v.created_by} 存</span>
                </div>
              ))}</div>
            )}
            {open && <div className="fact-list">{open.facts.map((f) => (
              <div key={f.fact_id} className="gold-claim"><span>{f.fact}</span><span className="muted">来源：{f.source_url}</span></div>
            ))}</div>}
            <div style={{ marginTop: 16, textAlign: 'right' }}>
              {open && <><button className="btn" onClick={() => setOpen(null)}>返回</button>{' '}</>}
              <button className="btn" onClick={close}>{box === 'save' ? '先不存' : '关闭'}</button>{' '}
              {box === 'save' && <button className="btn btn-primary" onClick={save}>存下来</button>}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
