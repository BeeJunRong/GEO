import { useState } from 'react';
import { api, fmtTime, type ReplyAccount, type ReplyBoard } from '../api';

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

function SettingsModal({ a, board, onClose, onDone }: { a: ReplyAccount; board: ReplyBoard; onClose: () => void; onDone: () => void }) {
  const [read, setRead] = useState(a.read);
  const [limits, setLimits] = useState(a.limits);
  const [permit, setPermit] = useState('');
  const [operator, setOperator] = useState('');
  const [err, setErr] = useState('');
  const act = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); onDone(); } catch (e) { setErr(errText(e)); } };
  // 没有官方回复接口的平台，只有「人点发送」这一项用得上
  const fields = board.limit_fields.filter((f) => a.reply_api || f.key === 'click_per_day');
  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal fact-edit" style={{ maxHeight: '88vh', overflow: 'auto' }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">{a.platform_label}：{a.name}</div>
        {err && <div className="error">{err}</div>}
        <form className="fact-edit" onSubmit={(e) => { e.preventDefault(); act(() => api.replySettings(a.account_id, { ...(a.reply_api ? { read } : {}), limits })); }}>
          {a.reply_api && <div className="gold-choice"><label><input type="checkbox" checked={read} onChange={(e) => setRead(e.target.checked)} />用官方接口读自己文章下的留言</label></div>}
          {fields.map((f) => <label key={f.key}>{f.label}（默认 {f.default}）
            <input required type="number" min={f.low} max={f.high} value={limits[f.key] ?? ''} onChange={(e) => setLimits({ ...limits, [f.key]: +e.target.value })} /></label>)}
          <button className="btn btn-primary">保存设置</button>
        </form>
        {a.reply_api && <>
          <h3>自动发送</h3>
          <div className="warn">目前没有一个平台确认允许自动发送，先不要打开。</div>
          {a.auto.on ? <>
            <div className="muted">{a.auto.at && fmtTime(a.auto.at)} 由 {a.auto.by} 打开，操作人 {a.auto.operator}。许可凭证：{a.auto.permit}</div>
            <button className="btn" onClick={() => act(() => api.autoReply(a.account_id, { on: false }))}>关掉自动发送</button>
          </> : (
            <form className="fact-edit" onSubmit={(e) => { e.preventDefault(); act(() => api.autoReply(a.account_id, { on: true, permit, operator })); }}>
              <label>平台许可的凭证<textarea required rows={3} placeholder="平台的谁、哪天、怎么答复的，原话存在哪里" value={permit} onChange={(e) => setPermit(e.target.value)} /></label>
              <label>操作人<input required value={operator} onChange={(e) => setOperator(e.target.value)} /></label>
              <div className="muted">只发问参数、怎么买、统一规定这几类，而且要命中标准答案、有人值班。</div>
              <button className="btn">打开自动发送</button>
            </form>)}
        </>}
        <div style={{ textAlign: 'right' }}><button className="btn" onClick={onClose}>关闭</button></div>
      </div>
    </div>
  );
}

/** 每个账号读不读留言、自动发送开没开、今天发了几条。 */
export default function ReplyAccounts({ board, canSet, onChanged }: { board: ReplyBoard; canSet: boolean; onChanged: () => void }) {
  const [open, setOpen] = useState('');
  const [err, setErr] = useState('');
  const a = board.accounts.find((x) => x.account_id === open);
  const duty = async (id: string) => { setErr(''); try { await api.replyDuty(id); } catch (e) { setErr(errText(e)); } finally { onChanged(); } };
  return <>
    <h2>账号</h2>
    {err && <div className="error">{err}</div>}
    {board.accounts.length === 0 ? <div className="empty">还没有渠道账号，到「优化 › 发布」由运营新建</div> : (
      <div className="table-scroll"><table><thead><tr><th>账号</th><th>评论怎么来</th><th>自动发送</th><th>今天</th><th /></tr></thead>
        <tbody>{board.accounts.map((x) => (
          <tr key={x.account_id}>
            <td>{x.platform_label}：{x.name}{!x.enabled && <div><span className="badge badge-gray">账号停用</span></div>}</td>
            <td>{!x.reply_api ? '粘贴' : x.read ? '定时读留言' : '没有打开读留言，可以粘贴'}
              {x.read_at && <div className="muted">上次读：{fmtTime(x.read_at)}</div>}
              {x.read_note && <div className="muted" style={{ overflowWrap: 'anywhere' }}>{x.read_note}</div>}</td>
            <td>{!x.reply_api ? <span className="muted">平台没有接口，不能自动发</span>
              : <><span className={`badge ${x.auto.on ? 'badge-amber' : 'badge-gray'}`}>{x.auto.on ? '开着' : '关着'}</span>
                {!x.auto.on && x.auto.stopped && <div className="muted">{fmtTime(x.auto.stopped.at)} {x.auto.stopped.by} 停的：{x.auto.stopped.reason}</div>}
                {x.auto.on && <div className="muted">{x.duty ? `${x.duty.by} 值班到 ${fmtTime(x.duty.until)}` : '没有人值班，不会自动发'}</div>}</>}</td>
            <td>人发了 {x.click_today} 条{x.reply_api && <>，自动 {x.auto_today} 条</>}</td>
            <td><div className="row-acts">
              {x.auto.on && !x.duty && <button className="btn" onClick={() => duty(x.account_id)}>今天我值班</button>}
              {canSet && <button className="btn" onClick={() => setOpen(x.account_id)}>设置</button>}
            </div></td>
          </tr>))}</tbody></table></div>)}
    {a && <SettingsModal a={a} board={board} onClose={() => setOpen('')} onDone={() => { setOpen(''); onChanged(); }} />}
  </>;
}
