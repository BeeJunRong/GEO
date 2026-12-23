import { useEffect, useState } from 'react';
import { api, type ContentFormats, type GenResult } from '../api';
import { errText } from './ui';

export interface Writing { question_id: string; question: string; format: string; site: string }

/** 选稿型和要发的网站，然后排队写。从别的页面带过来的先选好。 */
export default function WriteModal({ start, onClose, onQueued }: { start: Writing; onClose: () => void; onQueued: (r: GenResult) => void }) {
  const [w, setW] = useState(start);
  const [options, setOptions] = useState<ContentFormats | null>(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.contentFormats().then(setOptions).catch((e) => setErr(errText(e))); }, []);
  const all = options?.sites ?? [];
  const fits = all.filter((s) => !s.formats.length || s.formats.includes(w.format));
  const others = all.filter((s) => !fits.includes(s));
  const site = all.find((s) => s.site_id === w.site);
  const go = async () => {
    setErr(''); setBusy(true);
    try { onQueued(await api.genContent(w.question_id, w.format, w.site)); } catch (e) { setErr(errText(e)); setBusy(false); }
  };
  const option = (s: ContentFormats['sites'][number]) => <option key={s.site_id} value={s.site_id}>{s.name}{s.publish === 'unknown' ? '（能不能发还没查过）' : ''}</option>;
  return (
    <div className="modal-mask"><div className="modal">
      <div className="modal-head">写一篇新的：{w.question}</div>
      {err && <div className="error">{err}</div>}
      {options && <>
        <h3>稿型</h3>
        <div className="gold-choice">{options.formats.map((f) => (
          <label key={f.id} title={f.where}><input type="radio" name="format" checked={w.format === f.id} onChange={() => setW({ ...w, format: f.id })} />{f.label}</label>))}</div>
        <div className="muted" style={{ marginTop: 4 }}>适合：{options.formats.find((f) => f.id === w.format)?.where}</div>
        <h3>要发的网站</h3>
        <select aria-label="要发的网站" value={w.site} onChange={(e) => setW({ ...w, site: e.target.value })}>
          <option value="">还没定</option>
          {fits.map(option)}
          {others.length > 0 && <optgroup label="这种稿型不常发">{others.map(option)}</optgroup>}
        </select>
        {site && !fits.includes(site) && <div className="warn" style={{ marginTop: 8 }}>{site.name}的资料里没有写适合这种稿型。</div>}
        {site?.ad_label && <div className="note-box" style={{ marginTop: 8 }}>这个网站要求标明广告：{site.ad_label}</div>}
        <div className="muted" style={{ marginTop: 12 }}>以品牌方的身份写，在后台做，一般要几分钟，可以离开这个页面。</div>
        {!options.worker_alive && <div className="warn" style={{ marginTop: 8 }}>执行进程没有在运行，排上队也不会开始写，请找技术同事启动。</div>}
      </>}
      <div className="toolbar" style={{ margin: '14px 0 0', justifyContent: 'flex-end' }}>
        <button className="btn" disabled={busy} onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={busy || !options} onClick={go}>开始写</button>
      </div>
    </div></div>
  );
}

/** 排队以后告诉人结果。 */
export const queuedText = (r: GenResult) => (r.status === 'queued' ? '已经排队，进度看「优化 › 稿件」。'
  : `没有写成：${r.message || r.reasons.join('；')}。缺的资料看「品牌资料 › 缺什么资料」。`);
