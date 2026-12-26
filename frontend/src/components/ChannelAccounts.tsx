import { useState } from 'react';
import { api, fmtTime, type AccountSettings, type ChannelAccount, type ChannelPlatform, type Consent } from '../api';

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const NEW: AccountSettings & { platform: string } = { platform: '', name: '', per_day: 1, gap_minutes: 60, origin_url: '' };

/** 新建和修改共用的几项。 */
function Settings({ v, set, origin }: { v: AccountSettings; set: (b: Partial<AccountSettings>) => void; origin?: string }) {
  return <>
    <label>显示名<input required maxLength={50} placeholder="平台上看到的账号名" value={v.name} onChange={(e) => set({ name: e.target.value })} /></label>
    <label>每天最多几篇<input required type="number" min={1} max={50} value={v.per_day || ''} onChange={(e) => set({ per_day: +e.target.value })} /></label>
    <label>两篇最少隔几分钟<input required type="number" min={1} max={10080} value={v.gap_minutes || ''} onChange={(e) => set({ gap_minutes: +e.target.value })} /></label>
    {origin && <label>{origin}
      <input required type="url" placeholder="https://…" value={v.origin_url} onChange={(e) => set({ origin_url: e.target.value })} /></label>}
  </>;
}

function EditModal({ a, platform, onClose, onDone }: { a: ChannelAccount; platform: ChannelPlatform; onClose: () => void; onDone: () => void }) {
  const [v, setV] = useState<AccountSettings>({ name: a.name, per_day: a.per_day, gap_minutes: a.gap_minutes, origin_url: a.origin_url });
  const [auto, setAuto] = useState(a.auto);
  const [c, setC] = useState<Consent>({ agreed_by: a.consent?.agreed_by || '', agreed_on: a.consent?.agreed_on || '', note: a.consent?.note || '' });
  const [reason, setReason] = useState('');
  const [err, setErr] = useState('');
  const act = async (fn: () => Promise<unknown>) => {
    setErr('');
    try { await fn(); onDone(); } catch (e) { setErr(errText(e)); }
  };
  const save = (e: React.FormEvent) => {
    e.preventDefault();
    act(() => api.editAccount(a.account_id, { name: v.name, per_day: v.per_day, gap_minutes: v.gap_minutes,
      ...(platform.needs_origin ? { origin_url: v.origin_url } : {}), ...(platform.way === 'direct' ? { auto } : {}) }));
  };
  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal fact-edit" style={{ maxHeight: '88vh', overflow: 'auto' }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">{a.platform_label}：{a.name}</div>
        {err && <div className="error">{err}</div>}
        <form className="fact-edit" onSubmit={save}>
          <Settings v={v} set={(b) => setV({ ...v, ...b })} origin={platform.needs_origin ? platform.origin_label : ''} />
          {platform.way === 'direct' && <div className="gold-choice"><label>
            <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} />审核通过后自动发（只发打开以后才审完、也选好标识的稿）</label></div>}
          <button className="btn btn-primary">保存设置</button>
        </form>
        <h3>客户同意由我们代发</h3>
        {a.consent && <div className="muted">{fmtTime(a.consent.recorded_at)} 由 {a.consent.recorded_by} 记下</div>}
        <form className="fact-edit" onSubmit={(e) => { e.preventDefault(); act(() => api.editAccount(a.account_id, { consent: c })); }}>
          <label>客户那边谁同意的<input required value={c.agreed_by} onChange={(e) => setC({ ...c, agreed_by: e.target.value })} /></label>
          <label>哪天<input required type="date" value={c.agreed_on} onChange={(e) => setC({ ...c, agreed_on: e.target.value })} /></label>
          <label>说明<input required placeholder="例如合同第几条，或邮件在哪里" value={c.note} onChange={(e) => setC({ ...c, note: e.target.value })} /></label>
          <button className="btn">保存客户同意的记录</button>
        </form>
        {a.enabled && <>
          <h3>停用</h3>
          <form className="toolbar" onSubmit={(e) => { e.preventDefault(); act(() => api.accountState(a.account_id, false, reason)); }}>
            <input required aria-label="停用原因" placeholder="写一下原因" style={{ flex: 1 }} value={reason} onChange={(e) => setReason(e.target.value)} />
            <button className="btn">停用</button>
          </form>
        </>}
        <div style={{ textAlign: 'right' }}><button className="btn" onClick={onClose}>关闭</button></div>
      </div>
    </div>
  );
}

/** 渠道账号。运营和管理员能改，编辑只能看。 */
export default function ChannelAccounts({ accounts, platforms, canEdit, onChanged }: {
  accounts: ChannelAccount[]; platforms: ChannelPlatform[]; canEdit: boolean; onChanged: () => void;
}) {
  const [v, setV] = useState(NEW);
  const [open, setOpen] = useState('');
  const [adding, setAdding] = useState(false);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [trying, setTrying] = useState('');
  const of = (key: string) => platforms.find((p) => p.key === key);
  const act = async (fn: () => Promise<unknown>) => {
    setErr('');
    try { await fn(); onChanged(); } catch (e) { setErr(errText(e)); }
  };
  const add = (e: React.FormEvent) => {
    e.preventDefault();
    act(async () => { const r = await api.addAccount(v); setAdding(false); setV(NEW); setOpen(r.account_id); });
  };
  const check = async (a: ChannelAccount) => {
    setErr(''); setMsg(''); setTrying(a.account_id);
    try { setMsg(`${a.name}：${(await api.checkAccount(a.account_id)).message}`); } catch (e) { setErr(`${a.name}：${errText(e)}`); }
    setTrying('');
  };
  const editing = accounts.find((a) => a.account_id === open);
  const how = editing && of(editing.platform);

  return <>
    <h2>渠道账号</h2>
    {err && !adding && <div className="error">{err}</div>}
    {msg && <div className="ok">{msg}</div>}
    {canEdit && <div className="toolbar"><button className="btn" onClick={() => setAdding(true)}>新建账号</button></div>}
    {adding && <div className="modal-mask" onClick={() => setAdding(false)}>
      <form className="modal fact-edit" onClick={(e) => e.stopPropagation()} onSubmit={add}>
        <div className="modal-head">新建账号</div>
        {err && <div className="error">{err}</div>}
        <label>平台<select required value={v.platform} onChange={(e) => setV({ ...v, platform: e.target.value })}>
          <option value="">选择平台</option>
          {platforms.map((p) => <option key={p.key} value={p.key}>{p.label}（{WAY[p.way]}）</option>)}
        </select></label>
        <Settings v={v} set={(b) => setV({ ...v, ...b })} origin={of(v.platform)?.needs_origin ? of(v.platform)?.origin_label : ''} />
        <div className="row-acts"><button className="btn btn-primary">新建</button><button type="button" className="btn" onClick={() => setAdding(false)}>取消</button></div>
      </form>
    </div>}
    {accounts.length === 0 ? <div className="empty">还没有账号。由运营新建，记下客户同意以后才能启用。</div> : (
      <div className="table-scroll"><table>
        <thead><tr><th>账号</th><th>状态</th><th>客户同意</th><th>密钥</th><th>今天</th>{canEdit && <th />}</tr></thead>
        <tbody>{accounts.map((a) => (
          <tr key={a.account_id}>
            <td>{a.platform_label}：{a.name}<div className="muted">{a.account_id}{a.auto && '，审核通过后自动发'}</div></td>
            <td><span className={`badge ${a.enabled ? 'badge-green' : a.stopped ? 'badge-red' : 'badge-gray'}`}>{a.enabled ? '在用' : a.stopped ? '已停用' : '没启用'}</span>
              {a.stopped && <div className="muted">{fmtTime(a.stopped.at)} {a.stopped.by}：{a.stopped.reason}</div>}</td>
            <td>{a.consent ? <>{a.consent.agreed_by}<div className="muted">{a.consent.agreed_on}</div></> : <span className="badge badge-amber">没有记录</span>}</td>
            <td>{!of(a.platform)?.key_fields.length ? <span className="muted">不用</span> : a.keys_ok ? '已填'
              : <><span className="badge badge-amber">没填</span><div className="muted">请管理员在服务器的密钥文件里填，名字是 {a.account_id}，要有 {of(a.platform)?.key_fields.join('、')}</div></>}</td>
            <td>{a.day_used} / {a.per_day} 篇<div className="muted">间隔 {a.gap_minutes} 分钟</div></td>
            {canEdit && <td><div className="row-acts">
              <button className="btn" onClick={() => setOpen(a.account_id)}>设置</button>
              {of(a.platform)?.can_check && a.keys_ok && <button className="btn" disabled={!!trying} onClick={() => check(a)}>{trying === a.account_id ? '正在试…' : '测试连接'}</button>}
              {!a.enabled && <button className="btn" onClick={() => act(() => api.accountState(a.account_id, true))}>启用</button>}
            </div></td>}
          </tr>))}</tbody>
      </table></div>)}
    {editing && how && <EditModal key={editing.account_id} a={editing} platform={how} onClose={() => setOpen('')} onDone={() => { setOpen(''); onChanged(); }} />}
  </>;
}

export const WAY: Record<ChannelPlatform['way'], string> = { direct: '系统发', draft_box: '写进草稿箱，人来发布', manual: '自己复制去发' };
