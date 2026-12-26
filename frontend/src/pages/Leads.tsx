import { useEffect, useState } from 'react';
import { api, fmtTime, isWeb, type Lead, type LeadBoard, type LeadForm, type LeadFormIn, type LeadStatus } from '../api';
import CopyField from '../components/CopyField';
import { errText } from '../components/ui';

const BADGE: Record<LeadStatus, string> = { new: 'badge-red', doing: 'badge-amber', won: 'badge-green', lost: 'badge-gray', junk: 'badge-gray' };
const EMPTY: LeadFormIn = { title: '', intro: '', owner: '', contact: '', public_url: window.location.origin, keep_days: 180, lang: 'zh' };

/** 建一张表，或者改它。读者看得到的都在这里。 */
function Edit({ form, days, onClose, onSaved }: { form: LeadForm | null; days: number[]; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState<LeadFormIn>(form ?? EMPTY);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const save = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setBusy(true);
    const { title, intro, owner, contact, public_url, keep_days, lang } = f;
    const b = { title, intro, owner, contact, public_url, keep_days, lang };
    try { await (form ? api.setLeadForm(form.form_id, b) : api.addLeadForm(b)); onSaved(); } catch (x) { setErr(errText(x)); setBusy(false); }
  };
  return (
    <div className="modal-mask"><form className="modal modal-wide fact-edit" onSubmit={save}>
      <div className="modal-head">{form ? '改留言表' : '建一张留言表'}</div>
      {err && <div className="error">{err}</div>}
      <label>标题<input required maxLength={60} placeholder="例如：有问题？给我们留言" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></label>
      <label>说明，选填<input maxLength={300} placeholder="例如：一个工作日内回复" value={f.intro} onChange={(e) => setF({ ...f, intro: e.target.value })} /></label>
      <label>收留言的公司全称<input required maxLength={80} value={f.owner} onChange={(e) => setF({ ...f, owner: e.target.value })} /></label>
      <label>读者想删掉自己的留言时找谁<input required maxLength={100} placeholder="邮箱或电话，读者看得到" value={f.contact} onChange={(e) => setF({ ...f, contact: e.target.value })} /></label>
      <label>留言保存多久<select value={f.keep_days} onChange={(e) => setF({ ...f, keep_days: Number(e.target.value) })}>{days.map((d) => <option key={d} value={d}>{d} 天</option>)}</select></label>
      <label>表上用什么语言<select value={f.lang} onChange={(e) => setF({ ...f, lang: e.target.value as 'zh' | 'en' })}><option value="zh">中文</option><option value="en">英文</option></select></label>
      <label>本系统的公网地址<input required maxLength={200} value={f.public_url} onChange={(e) => setF({ ...f, public_url: e.target.value })} />
        <small className="muted">读者要打得开。127.0.0.1 这样的地址只有自己能打开，表放出去没有用。</small></label>
      <p className="muted">读者要勾选同意才能发。表上会写明是哪家公司收、用来做什么、存多久、怎么删。</p>
      <div className="row-acts"><button className="btn btn-primary" disabled={busy}>{busy ? '正在保存…' : '保存'}</button>
        <button type="button" className="btn" disabled={busy} onClick={onClose}>取消</button></div>
    </form></div>
  );
}

function FormCard({ f, onEdit, act }: { f: LeadForm; onEdit: () => void; act: (fn: () => Promise<unknown>) => void }) {
  const [show, setShow] = useState(false);
  const frame = `<iframe src="${f.url}" title="${f.title.replace(/"/g, '&quot;')}" style="width:100%;height:620px;border:0"></iframe>`;
  return (
    <div className="note-box">
      <b>{f.title}</b> <span className={`badge ${f.on ? 'badge-green' : 'badge-gray'}`}>{f.on ? '在收' : '停了'}</span>
      <span className="muted">　{f.owner}，保存 {f.keep_days} 天</span>
      <div className="row-acts" style={{ marginTop: 8 }}>
        <button className="btn" onClick={() => setShow(!show)}>{show ? '收起' : '怎么放到官网上'}</button>
        <a className="btn" href={f.url} target="_blank" rel="noreferrer">打开看看</a>
        <button className="btn" onClick={onEdit}>修改</button>
        <button className="btn" onClick={() => act(() => api.setLeadForm(f.form_id, { on: !f.on }))}>{f.on ? '停用' : '启用'}</button>
        <button className="btn" onClick={() => { if (window.confirm(`删掉「${f.title}」？放在官网上的表会打不开，收到的留言还在。`)) act(() => api.delLeadForm(f.form_id)); }}>删除</button>
      </div>
      {show && <div className="lead-put">
        <CopyField name="网址" text={f.url} rows={1} note="做成按钮或者链接" />
        <CopyField name="嵌入代码" text={frame} rows={3} note="直接显示在网页里，交给管网站的同事" />
        <p className="muted">{f.in_articles ? '还可以在发布时选它附在官网文章后面，这样知道留言是哪篇文章带来的。' : '现在不能附在官网文章后面：公网地址要以 https:// 开头，不能是本机的。'}</p>
      </div>}
    </div>
  );
}

function LeadModal({ x, statuses, onClose, onDone }: { x: Lead; statuses: LeadBoard['statuses']; onClose: () => void; onDone: () => void }) {
  const [status, setStatus] = useState(x.status);
  const [note, setNote] = useState(x.note);
  const [err, setErr] = useState('');
  const run = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); onDone(); } catch (e) { setErr(errText(e)); } };
  return (
    <div className="modal-mask" onClick={onClose}><div className="modal modal-wide" onClick={(e) => e.stopPropagation()}>
      <div className="modal-head">{fmtTime(x.at)} 的留言</div>
      {err && <div className="error">{err}</div>}
      {x.erased ? <div className="empty">内容已经抹掉了，只留着时间和来源</div> : <dl className="lead-view">
        <dt>称呼</dt><dd translate="no">{x.name || '没有写'}</dd><dt>联系方式</dt><dd translate="no">{x.contact}</dd><dt>内容</dt><dd translate="no" className="draft-text">{x.message || '没有写'}</dd></dl>}
      <p className="muted">{x.article ? <>来自文章：{isWeb(x.article_url) ? <a href={x.article_url} target="_blank" rel="noreferrer">{x.article}</a> : x.article}</> : x.came_from ? `来自网站 ${x.came_from}` : '直接打开留言表的'}
        {!x.erased && `。${fmtTime(x.erase_at)} 以后自动抹掉`}</p>
      <form className="fact-edit" onSubmit={(e) => { e.preventDefault(); run(() => api.setLead(x.lead_id, status, x.erased ? undefined : note)); }}>
        <label>跟进到哪了<select value={status} onChange={(e) => setStatus(e.target.value as LeadStatus)}>{statuses.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}</select></label>
        {!x.erased && <label>备注<textarea rows={3} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} /></label>}
        <div className="row-acts"><button className="btn btn-primary">保存</button><button type="button" className="btn" onClick={onClose}>关闭</button>
          {!x.erased && <button type="button" className="btn" onClick={() => { if (window.confirm('抹掉称呼、联系方式、内容和备注？找不回来，也不进回收站。')) run(() => api.eraseLead(x.lead_id)); }}>抹掉这条</button>}</div>
      </form>
    </div></div>
  );
}

/** 首页 › 留言：官网上的留言表收到了什么，是哪篇文章带来的。 */
export default function Leads() {
  const [board, setBoard] = useState<LeadBoard | null>(null);
  const [edit, setEdit] = useState<LeadForm | 'new' | null>(null);
  const [openId, setOpenId] = useState('');
  const [err, setErr] = useState('');
  const load = () => api.leads().then(setBoard);
  useEffect(() => { load().catch((e) => setErr(errText(e))); }, []);
  const act = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); await load(); } catch (e) { setErr(errText(e)); } };
  const label = new Map(board?.statuses.map((s) => [s.key, s.label]));
  const open = board?.leads.find((x) => x.lead_id === openId);
  return (
    <div>
      <h1 className="page-title">谁来问过我们？</h1>
      <div className="page-sub">在官网上放一张留言表，这里能看到谁留了言、是哪篇文章带来的。留言里有个人信息，只有管理员和运营看得到，到期自动抹掉。</div>
      {err && <div className="error">{err}</div>}
      {!board ? !err && <div className="empty">正在读取…</div> : <>
        <section className="dash-card">
          <header><div><h2>留言表</h2><p className="muted">放到官网上，或者在发布时附在文章后面。</p></div>
            <button className="btn btn-primary" onClick={() => setEdit('new')}>建一张表</button></header>
          {board.forms.map((f) => <FormCard key={f.form_id} f={f} onEdit={() => setEdit(f)} act={act} />)}
          {!board.forms.length && <div className="empty">还没有留言表。要先有自己的官网，并且本系统有一个读者打得开的地址。</div>}
        </section>
        {board.sources.length > 0 && <><h2>哪里带来的</h2>
          <div className="table-scroll"><table><thead><tr><th>来源</th><th>留言</th><th>谈成</th></tr></thead>
            <tbody>{board.sources.map((s) => <tr key={s.name + s.url}><td>{isWeb(s.url) ? <a href={s.url} target="_blank" rel="noreferrer">{s.name}</a> : s.name}</td><td>{s.n} 条</td><td>{s.won} 条</td></tr>)}</tbody></table></div></>}
        <div className="toolbar" style={{ marginTop: 18 }}><h2 style={{ margin: 0 }}>留言</h2>{board.leads.some((x) => !x.erased) && <button className="btn" onClick={() => act(api.exportLeads)}>导出表格</button>}</div>
        {!board.leads.length ? <div className="empty">还没有收到留言</div> : (
          <div className="table-scroll"><table><thead><tr><th>时间</th><th>谁</th><th>问什么</th><th>来源</th><th>状态</th><th /></tr></thead>
            <tbody>{board.leads.map((x) => (
              <tr key={x.lead_id}><td>{fmtTime(x.at)}</td>
                <td translate="no">{x.erased ? '—' : <>{x.name}<div className="muted">{x.contact}</div></>}</td>
                <td>{x.erased ? <span className="muted">已抹掉</span> : <span translate="no">{x.message.slice(0, 60)}{x.message.length > 60 && '…'}</span>}{x.note && <div className="muted" translate="no">{x.note}</div>}</td>
                <td>{x.article || x.came_from || '直接打开的'}</td>
                <td><span className={`badge ${BADGE[x.status]}`}>{label.get(x.status)}</span></td>
                <td><button className="btn" onClick={() => setOpenId(x.lead_id)}>看和跟进</button></td></tr>))}</tbody></table></div>)}
      </>}
      {edit && board && <Edit form={edit === 'new' ? null : edit} days={board.keep_days} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); act(async () => undefined); }} />}
      {open && board && <LeadModal key={open.lead_id} x={open} statuses={board.statuses} onClose={() => setOpenId('')} onDone={() => { setOpenId(''); act(async () => undefined); }} />}
    </div>
  );
}
