import { useEffect, useState } from 'react';
import { api, fmtTime, type ShareLink } from '../api';
import CopyField from './CopyField';
import { Drawer, errText, Seg } from './ui';

const STATE = { open: ['badge-green', '能打开'], expired: ['badge-gray', '到期了'], revoked: ['badge-gray', '收回了'] } as const;

/** 给没有账号的人看一份报告：建链接、看打开了几次、收回。 */
export default function Share({ runId, title, onClose }: { runId: string; title: string; onClose: () => void }) {
  const [links, setLinks] = useState<ShareLink[] | null>(null);
  const [days, setDays] = useState<'7' | '30' | '90'>('7');
  const [made, setMade] = useState('');
  const [err, setErr] = useState('');
  const load = () => { api.shares(runId).then(setLinks).catch((e) => setErr(errText(e))); };
  useEffect(load, [runId]);
  const act = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); load(); } catch (e) { setErr(errText(e)); } };
  return (
    <Drawer title={`分享：${title}`} onClose={onClose}>
      {err && <div className="error">{err}</div>}
      <p className="muted">拿到链接的人不用登录就能看，也能转给别人。只能看这一份，到期、收回或者报告撤回后就打不开。</p>
      <div className="toolbar">
        <Seg label="几天内能看" value={days} onChange={setDays} options={[['7', '7 天'], ['30', '30 天'], ['90', '90 天']]} />
        <button className="btn btn-primary" onClick={() => act(async () => setMade(api.shareUrl((await api.addShare(runId, Number(days))).token)))}>建一条链接</button>
      </div>
      {made && <div className="share-new"><CopyField name="链接" text={made} rows={3} note="只在这里显示一次，关掉就看不到了" /></div>}
      {links && links.length > 0 && <table>
        <thead><tr><th>谁建的</th><th>到什么时候</th><th>打开过</th><th>状态</th><th></th></tr></thead>
        <tbody>{links.map((l) => (
          <tr key={l.share_id}><td>{l.created_by}</td><td className="muted">{fmtTime(l.expires_at)}</td>
            <td title={l.last_view_at ? `最近一次 ${fmtTime(l.last_view_at)}` : ''}>{l.views} 次</td>
            <td><span className={`badge ${STATE[l.state][0]}`}>{STATE[l.state][1]}</span></td>
            <td>{l.state === 'open' && <button className="btn" onClick={() => act(() => api.delShare(l.share_id))}>收回</button>}</td></tr>))}</tbody>
      </table>}
    </Drawer>
  );
}
