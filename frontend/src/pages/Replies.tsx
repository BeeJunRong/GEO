import { useEffect, useState } from 'react';
import { api, fmtTime, getUser, type CommentItem, type CommentResult, type CommentStatus, type CommentTab, type ReplyBoard } from '../api';
import CopyField from '../components/CopyField';
import ReplyAccounts from '../components/ReplyAccounts';
import ReplyAnswers from '../components/ReplyAnswers';

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const TABS: Record<CommentTab, string> = { now: '要马上处理', wait: '等人点发送', done: '已处理' };
const BADGE: Record<CommentStatus, string> = {
  new: 'badge-gray', ready: 'badge-blue', sending: 'badge-blue', human: 'badge-amber', failed: 'badge-red', unknown: 'badge-red',
  replied: 'badge-green', ignored: 'badge-gray', closed: 'badge-gray',
};
const LABEL: Record<CommentResult, string> = {
  replied: '已回', not_sent: '没回上', ignored: '不回', human: '转人工', again: '重新判', closed: '处理完了', wrong: '答错了',
};
// 要写一句话的，和写什么
const NOTE: Partial<Record<CommentResult, string>> = { closed: '怎么处理的，例如已在后台回复、已转客服', wrong: '用户说哪里错了。这条标准答案会马上停用，要重新审核' };

function PasteModal({ board, onClose, onDone }: { board: ReplyBoard; onClose: () => void; onDone: () => void }) {
  const [v, setV] = useState({ account_id: '', title: '', url: '', text: '' });
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setMsg(''); setBusy(true);
    try {
      const r = await api.pasteComments({ account_id: v.account_id, title: v.title, url: v.url, texts: v.text.split('\n').filter((x) => x.trim()) });
      setMsg(`收下 ${r.added} 条${r.same ? `，${r.same} 条以前收过` : ''}`); setV({ ...v, text: '' }); onDone();
    } catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  };
  return (
    <div className="modal-mask" onClick={onClose}>
      <form className="modal modal-wide fact-edit" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <div className="modal-head">粘贴评论</div>
        {err && <div className="error">{err}</div>}
        {msg && <div className="ok">{msg}</div>}
        <label>哪个账号<select required value={v.account_id} onChange={(e) => setV({ ...v, account_id: e.target.value })}>
          <option value="">选择账号</option>
          {board.accounts.map((a) => <option key={a.account_id} value={a.account_id}>{a.platform_label}：{a.name}</option>)}
        </select></label>
        <label>在哪条内容下面<input required maxLength={200} placeholder="内容的标题" value={v.title} onChange={(e) => setV({ ...v, title: e.target.value })} /></label>
        <label>内容的网址（选填）<input type="url" placeholder="https://…" value={v.url} onChange={(e) => setV({ ...v, url: e.target.value })} /></label>
        <label>评论，一行一条，一次最多 100 条<textarea required rows={10} value={v.text} onChange={(e) => setV({ ...v, text: e.target.value })} /></label>
        <div className="muted">不用粘贴昵称。手机号、邮箱、身份证号、地址会先遮住再存。</div>
        <div className="row-acts"><button className="btn btn-primary" disabled={busy}>收下</button><button type="button" className="btn" onClick={onClose}>关闭</button></div>
      </form>
    </div>
  );
}

/** 复制去回、改起草的回复、写说明，三件事共用一个弹窗。 */
function ItemModal({ c, act, onClose, onDone }: { c: CommentItem; act: CommentResult | 'copy' | 'edit'; onClose: () => void; onDone: () => void }) {
  const [text, setText] = useState(act === 'edit' ? c.reply?.text || '' : '');
  const [ready, setReady] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => { if (act === 'copy') api.replyText(c.comment_id).then((r) => setReady(r.text)).catch((e) => setErr(errText(e))); }, []);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setErr('');
    try {
      if (act === 'edit') await api.editReply(c.comment_id, c.reply!.no, text);
      else await api.commentResult(c.comment_id, act === 'copy' ? 'replied' : act, text);
      onDone();
    } catch (x) { setErr(errText(x)); }
  };
  const head = act === 'copy' ? '复制去回' : act === 'edit' ? '改回复' : LABEL[act];
  return (
    <div className="modal-mask" onClick={onClose}>
      <form className="modal modal-wide fact-edit" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <div className="modal-head">{head}：{c.platform_label} {c.account}</div>
        {err && <div className="error">{err}</div>}
        <div className="note-box">{c.text}</div>
        {act === 'copy' && !ready && !err && <div className="muted">正在读取…</div>}
        {ready && <><CopyField name="回复" text={ready} rows={4} note="到平台上回完，再点下面的「已回」" />
          {c.post.url && <div><a href={c.post.url} target="_blank" rel="noreferrer">打开这条内容</a></div>}</>}
        {act === 'edit' && <label>回复（最多 200 字，数字必须在引用的事实里）<textarea required rows={4} maxLength={200} value={text} onChange={(e) => setText(e.target.value)} /></label>}
        {act !== 'edit' && act !== 'copy' && <label>{NOTE[act]}<input required maxLength={500} value={text} onChange={(e) => setText(e.target.value)} /></label>}
        <div className="row-acts">
          {(act !== 'copy' || ready) && <button className="btn btn-primary">{act === 'copy' ? '已回' : act === 'edit' ? '保存' : '确定'}</button>}
          <button type="button" className="btn" onClick={onClose}>关闭</button>
        </div>
      </form>
    </div>
  );
}

function Row({ c, onOpen, act, busy }: {
  c: CommentItem; onOpen: (act: CommentResult | 'copy' | 'edit') => void; act: (fn: () => Promise<unknown>) => void; busy: boolean;
}) {
  const canGo = c.status === 'ready' || c.status === 'failed';
  return (
    <tr>
      <td style={{ minWidth: 220 }}><div style={{ overflowWrap: 'anywhere' }}>{c.text}</div>
        <div className="muted">{c.platform_label} {c.account}，{fmtTime(c.at)}<br />在《{c.post.title}》下面</div></td>
      <td style={{ minWidth: 180 }}>{c.type_label && <b>{c.type_label}</b>}{c.level_label && <span className="muted">（{c.level_label}）</span>}
        {c.why.map((w) => <div key={w} className="muted" style={{ overflowWrap: 'anywhere' }}>{w}</div>)}</td>
      <td style={{ minWidth: 220 }}>{c.reply && <><div style={{ overflowWrap: 'anywhere' }}>{c.reply.text}</div>
        <div className="muted">{c.reply.by_ai ? `AI 根据事实起草${c.reply.edited_by ? `，${c.reply.edited_by} 改过` : ''}` : `标准答案 ${c.reply.answer_id}，第 ${c.reply.answer_rev} 版`}</div></>}</td>
      <td style={{ minWidth: 160 }}><span className={`badge ${BADGE[c.status]}`}>{c.status_label}</span>
        {c.due_at && !['replied', 'ignored', 'closed'].includes(c.status) && <div className={c.overdue ? 'error' : 'muted'}>{c.overdue ? '已经过了' : '最晚'} {fmtTime(c.due_at)}</div>}
        {c.reason && <div className="muted" style={{ overflowWrap: 'anywhere' }}>{c.reason}</div>}
        {c.sent_at && <div className="muted">{c.auto ? '自动发送' : c.sent_by}，{fmtTime(c.sent_at)}</div>}
        {c.platform_says && c.platform_says !== c.reason && <div className="muted" style={{ overflowWrap: 'anywhere' }}>平台：{c.platform_says}</div>}
        {c.auto_wait && <div className="muted">没有自动发：{c.auto_wait}</div>}
        {c.wrong && <div className="muted">{c.wrong.by} 记下答错了：{c.wrong.note}</div>}</td>
      <td><div className="row-acts">
        {canGo && c.reply && (c.can_send
          ? <button className="btn btn-primary" disabled={busy} onClick={() => act(() => api.sendReply(c.comment_id, c.reply!.no))}>发送</button>
          : <button className="btn btn-primary" onClick={() => onOpen('copy')}>复制去回</button>)}
        {canGo && c.reply?.by_ai && <button className="btn" onClick={() => onOpen('edit')}>改回复</button>}
        {c.choices.filter((r) => !(r === 'replied' && c.status === 'ready')).map((r) => (
          <button key={r} className="btn" disabled={busy} onClick={() => (NOTE[r] ? onOpen(r) : act(() => api.commentResult(c.comment_id, r)))}>
            {r === 'replied' ? '已经回上了' : LABEL[r]}</button>))}
      </div></td>
    </tr>
  );
}

function Inbox({ canSet }: { canSet: boolean }) {
  const [tab, setTab] = useState<CommentTab>('now');
  const [board, setBoard] = useState<ReplyBoard | null>(null);
  const [open, setOpen] = useState<{ c: CommentItem; act: CommentResult | 'copy' | 'edit' } | null>(null);
  const [pasting, setPasting] = useState(false);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const load = async () => { try { setBoard(await api.replyBoard(tab)); } catch (e) { setErr(errText(e)); } };
  useEffect(() => {
    setErr(''); load();
    const timer = setInterval(load, 20_000);  // 急的评论随时会来
    return () => clearInterval(timer);
  }, [tab]);
  const act = async (fn: () => Promise<unknown>) => {
    setErr(''); setBusy(true);
    try { await fn(); } catch (e) { setErr(errText(e)); } finally { await load(); setBusy(false); }
  };
  if (!board) return err ? <div className="error">{err}</div> : <div className="muted">正在读取…</div>;
  return <>
    {err && <div className="error">{err}</div>}
    {!board.worker_alive && <div className="warn">执行进程没有在运行，不会读留言，也不会给评论分类。请管理员启动它。</div>}
    {board.stopped_posts.map((p) => (
      <div key={p.post_id} className="warn">《{p.title}》（{p.account}）停了自动回：{p.reason}。
        {canSet && <button className="btn" disabled={busy} onClick={() => act(() => api.resumePost(p.post_id))}>处理好了，恢复</button>}</div>))}
    <div className="toolbar">
      {(Object.keys(TABS) as CommentTab[]).map((k) => (
        <button key={k} className={k === tab ? 'btn btn-primary' : 'btn'} aria-pressed={k === tab} onClick={() => setTab(k)}>{TABS[k]}（{board.counts[k]}）</button>))}
      <button className="btn" onClick={() => setPasting(true)}>粘贴评论</button>
    </div>
    {board.items.length === 0 ? <div className="empty">这里没有评论</div> : (
      <div className="table-scroll"><table><thead><tr><th>评论</th><th>分类和依据</th><th>回复</th><th>状态</th><th /></tr></thead>
        <tbody>{board.items.map((c) => <Row key={c.comment_id} c={c} busy={busy} act={act} onOpen={(a) => setOpen({ c, act: a })} />)}</tbody></table></div>)}
    <ReplyAccounts board={board} canSet={canSet} onChanged={load} />
    {pasting && <PasteModal board={board} onClose={() => setPasting(false)} onDone={load} />}
    {open && <ItemModal c={open.c} act={open.act} onClose={() => { setOpen(null); load(); }} onDone={() => { setOpen(null); load(); }} />}
  </>;
}

export default function Replies() {
  const role = getUser()?.role || '';
  return (
    <div>
      <h1 className="page-title">哪些评论要回？</h1>
      <div className="page-sub">只回自己内容下面的评论，由人一条一条点。拿不准的、投诉和安全问题都转人工。</div>
      {role !== 'fact_reviewer' && <Inbox canSet={['admin', 'operator'].includes(role)} />}
      <ReplyAnswers />
    </div>
  );
}
