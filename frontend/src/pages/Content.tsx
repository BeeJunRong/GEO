import { useEffect, useState } from 'react';
import { api, getUser, isWeb, type ContentFormats, type Draft, type DraftDetail, type Pieces, type Placement, type ReviewKind } from '../api';
import type { Focus, PageKey } from '../App';
import { CITED } from './Answers';
import DraftPictures from '../components/DraftPictures';
import Pic from '../components/Pic';
import DraftSteps, { Paragraph } from '../components/DraftSteps';
import OutsideCheck from '../components/OutsideCheck';
import WriteModal, { queuedText, type Writing } from '../components/WriteModal';
import { Seg } from '../components/ui';

type Show = 'all' | 'writing' | 'stuck' | 'review' | 'ready';
const SHOWS: [Show, string][] = [['all', '全部'], ['writing', '在写'], ['stuck', '没写成'], ['review', '等审核'], ['ready', '可以发']];

const KIND: Record<ReviewKind, { label: string; hint: string; roles: string[] }> = {
  editor: { label: '内容审核', hint: '读起来通不通顺，有没有夸大', roles: ['admin', 'editor'] },
  fact: { label: '事实审核', hint: '数字、价格、参数和资料对不对得上', roles: ['admin', 'fact_reviewer'] },
};
const KINDS = Object.keys(KIND) as ReviewKind[];
const FORMAT: Record<string, string> = { qa: '问答', compare: '选购对比', product: '产品资料', social: '图文或口播脚本' };
const BUSY = ['queued', 'writing'];
const POLL_MS = 5000;
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
// 接口给的是不带时区的 UTC 时间，补上 Z 才会换成本地时间
const localTime = (s: string) => new Date(/Z|[+-]\d\d:\d\d$/.test(s) ? s : `${s}Z`).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' });

const reviewBadge = (d: Draft, k: ReviewKind) => {
  const r = d.reviews[k];
  return <span className={`badge ${!r ? 'badge-gray' : r.ok ? 'badge-green' : 'badge-red'}`}>{!r ? '待审' : r.ok ? '通过' : '不通过'}</span>;
};
const side = (pieces: Pieces, Mark: 'del' | 'ins') => pieces.map(([t, changed], i) => (changed ? <Mark key={i}>{t}</Mark> : <span key={i}>{t}</span>));

function DraftModal({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const { role, username } = getUser() || { role: '', username: '' };
  const [d, setD] = useState<DraftDetail | null>(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [all, setAll] = useState(false);
  const [notes, setNotes] = useState<Record<ReviewKind, string>>({ editor: '', fact: '' });
  const [form, setForm] = useState<{ title: string; summary: string; body: string } | null>(null); // 非空表示正在修改
  const [picking, setPicking] = useState(false); // 正在换配图

  const load = () => api.draft(id).then(setD);
  useEffect(() => { load().catch((e) => setErr(errText(e))); }, [id]);

  const act = async (fn: () => Promise<unknown>) => {
    setErr(''); setBusy(true);
    try { await fn(); await load(); onChanged(); return true; }
    catch (e) { setErr(errText(e)); return false; } finally { setBusy(false); }
  };
  const save = async () => {
    if (!d || !form) return;
    const body_paragraphs = form.body.split(/\n\s*\n/);
    if (await act(() => api.editDraft(id, { rev: d.rev, title: form.title, summary: form.summary, body_paragraphs }))) setForm(null);
  };

  const savePictures = async (pictures: Placement[]) => {
    if (d && await act(() => api.draftPictures(id, { rev: d.rev, pictures }))) setPicking(false);
  };
  const download = (format: 'docx' | 'md') => act(() => api.exportDraft(id, format, `${(d?.title || '稿子').replace(/[\\/:*?"<>|]/g, ' ')}.${format === 'docx' ? 'docx' : d?.images?.length ? 'zip' : 'md'}`));

  const isPatch = d?.kind === 'patch';
  const done = d?.status === 'approved';
  const rows = d?.rows.filter((r) => all || !isPatch || r.changed) || [];
  const same = d?.rows.filter((r) => !r.changed).length || 0;

  return (
    <div className="modal-mask" onClick={() => !form && !picking && onClose()}>
      <div className="modal modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">{isPatch ? '改自己的页面' : d?.kind === 'hub' ? '专题' : FORMAT[d?.format || ''] || '新内容'}{d?.question_text && `：${d.question_text}`}</div>
        {err && <div className="error">{err}</div>}
        {!d ? !err && <div className="muted">正在读取…</div> : <>
          {isWeb(d.page_url) && <div style={{ fontSize: 13 }}><a href={d.page_url} target="_blank" rel="noreferrer">打开现在的页面</a></div>}
          {d.changes && d.changes.length > 0 && <>
            <h3>系统改了什么</h3>
            {d.changes.map((c, i) => <div key={i} className="note-box">{c.what}</div>)}
          </>}
          {d.tips && d.tips.length > 0 && <>
            <h3>建议修改</h3>
            {d.tips.map((t) => <div key={t} className="note-box">{t}</div>)}
          </>}

          {!done && <>
            <h3>{BUSY.includes(d.status) ? '还在写' : d.status === 'pending_fact' ? '缺关键资料，没有写' : '没写成'}</h3>
            {BUSY.includes(d.status) ? <div className="muted">现在：{d.stage}</div> : d.last_reasons?.map((r, i) => <div key={i} className="note-box">{r}</div>)}
            {!form && d.last_text && KIND.editor.roles.includes(role) && (
              <div className="toolbar" style={{ margin: '10px 0 0' }}>
                <button className="btn btn-primary" onClick={() => setForm({ title: d.last_text!.title, summary: d.last_text!.summary, body: d.last_text!.body_paragraphs.join('\n\n') })}>
                  {d.last_text.body_paragraphs.length ? '我来改完' : '我来写'}</button>
                <span className="muted">存下来就进入两人审核</span>
              </div>)}
          </>}
          {!done && !form ? null : form ? <>
            <h3>修改内容</h3>
            <div style={{ display: 'grid', gap: 10 }}>
              <label className="muted">标题<input style={{ width: '100%', borderRadius: 12 }} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
              <label className="muted">摘要<textarea rows={2} value={form.summary} onChange={(e) => setForm({ ...form, summary: e.target.value })} /></label>
              <label className="muted">正文（两段之间空一行）<textarea rows={14} value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} /></label>
            </div>
            <div className="toolbar" style={{ margin: '10px 0 0' }}>
              <button className="btn btn-primary" disabled={busy} onClick={save}>保存</button>
              <button className="btn" disabled={busy} onClick={() => setForm(null)}>不改了</button>
              <span className="muted">{done ? '保存后两项审核要重新做。' : '保存后进入两人审核。'}数字必须在已确认的事实里。</span>
            </div>
          </> : <>
            <h3>{isPatch ? '改前和改后' : '全文'}</h3>
            <table className="diff">
              {isPatch && <thead><tr><th>改前</th><th>改后</th></tr></thead>}
              <tbody>{rows.map((r, i) => (
                <tr key={i}>
                  {isPatch && <td><div className="where">{r.where}</div>{side(r.before, 'del')}</td>}
                  <td><div className="where">{r.where}</div>{isPatch ? side(r.after, 'ins') : <Paragraph text={r.after.map(([t]) => t).join('')} />}</td>
                </tr>))}
              </tbody>
            </table>
            {!!d.images?.length && !picking && <><h3>配图</h3>
              <div className="pics">{d.images.map((x) => <figure key={x.picture_id}><Pic id={x.picture_id} note={x.note} />
                <figcaption>{x.note}<div className="muted">放在正文第 {x.after} 段后面</div></figcaption></figure>)}</div></>}
            {picking && <DraftPictures images={d.images ?? []} paragraphs={d.body_paragraphs} busy={busy} onSave={savePictures} onClose={() => setPicking(false)} />}
            {d.items && <><h3>这一页收的文章</h3>
              {d.items.map((x) => <div key={x.record_id} className="note-box">{isWeb(x.url) ? <a href={x.url} target="_blank" rel="noopener noreferrer">{x.title}</a> : x.title}<div className="muted">{x.summary}</div></div>)}</>}
            <div className="toolbar" style={{ margin: '10px 0 0' }}>
              {isPatch && same > 0 && <button className="btn" onClick={() => setAll(!all)}>{all ? '只看改动' : `显示没改的 ${same} 处`}</button>}
              {d.kind === 'hub' && <span className="muted">要修改，请到「优化 › 专题」</span>}
              {KIND.editor.roles.includes(role) && d.status === 'approved' && d.kind !== 'hub' && (
                <button className="btn" onClick={() => setForm({ title: d.title || '', summary: d.summary || '', body: d.body_paragraphs.join('\n\n') })}>修改内容</button>
              )}
              {KIND.editor.roles.includes(role) && !d.kind && !picking && <button className="btn" onClick={() => setPicking(true)}>{d.images?.length ? '换配图' : '加配图'}</button>}
              <button className="btn" disabled={busy} onClick={() => download('docx')}>导出 Word</button>
              <button className="btn" disabled={busy} onClick={() => download('md')}>导出 Markdown</button>
            </div>
          </>}

          {d.evidence.length > 0 && <><h3>这篇是由哪些回答引出来的</h3>
            {d.evidence.map((e) => <details key={e.key} className="note-box"><summary>{e.platform_label}{e.rounds.length > 0 && `第 ${e.rounds.join('、')} 轮`}：{e.why}</summary>
              {e.answers.map((a) => <div key={a.snapshot_id} className="quote"><b>{a.question}</b> <span className="muted">第 {a.round} 轮第 {a.repeat} 次{a.collected_at && `，${localTime(a.collected_at)}`}，{CITED[a.citation_state]}</span>
                <div style={{ whiteSpace: 'pre-wrap' }}>{a.text}</div>
                {a.urls.map((u) => <div key={u}>{isWeb(u) ? <a href={u} target="_blank" rel="noopener noreferrer">{u}</a> : u}</div>)}</div>)}
              {e.total > e.answers.length && <div className="muted">共 {e.total} 条，这里列了 {e.answers.length} 条</div>}</details>)}</>}

          <DraftSteps d={d} />

          {done && <>
          <h3>用到的事实</h3>
          {d.facts.length === 0 ? <div className="muted">没有引用事实</div> : d.facts.map((f) => (
            <div key={f.fact_id} className="note-box">
              {f.fact}{isWeb(f.source_url) && <>　<a href={f.source_url} target="_blank" rel="noreferrer">看来源</a></>}
            </div>
          ))}

          <h3>两人审核</h3>
          <div className="review-pair">
            {KINDS.map((k) => {
              const r = d.reviews[k];
              const other = d.reviews[k === 'editor' ? 'fact' : 'editor'];
              const mine = KIND[k].roles.includes(role);
              const review = (ok: boolean) => act(() => api.reviewDraft(id, { kind: k, ok, rev: d.rev, note: notes[k] }));
              return (
                <div key={k} className="note-box">
                  <b>{KIND[k].label}</b>　{reviewBadge(d, k)}
                  <div className="muted">{KIND[k].hint}</div>
                  {r && <div>{r.by}，{localTime(r.at)}{r.note && `：${r.note}`}</div>}
                  {!mine ? <div className="muted">由{k === 'editor' ? '编辑' : '审核员'}审核</div>
                    : other?.by === username ? <div className="muted">另一项是你审的，这项要换一位同事</div>
                      : <div className="toolbar">
                        <input aria-label={`${KIND[k].label}意见`} placeholder="意见（选填）" style={{ flex: 1, minWidth: 120 }} value={notes[k]}
                               onChange={(e) => setNotes({ ...notes, [k]: e.target.value })} />
                        <button className="btn btn-primary" disabled={busy || !!form} onClick={() => review(true)}>通过</button>
                        <button className="btn" disabled={busy || !!form} onClick={() => review(false)}>不通过</button>
                      </div>}
                </div>
              );
            })}
          </div>
          <div className={d.publishable ? 'ok' : 'muted'} style={{ marginTop: 12 }}>
            {d.publishable ? '两项审核都通过了，可以去「优化 › 发布」。' : `还不能投放：${d.block}。`}
          </div>
          </>}
        </>}
        <div style={{ marginTop: 14, textAlign: 'right' }}><button className="btn" onClick={onClose}>关闭</button></div>
      </div>
    </div>
  );
}

export default function Content({ focus, onNavigate }: { focus: Focus | null; onNavigate: (page: PageKey) => void }) {
  const canWrite = ['admin', 'editor'].includes(getUser()?.role ?? '');
  const [drafts, setDrafts] = useState<Draft[] | null>(null);
  const [options, setOptions] = useState<ContentFormats | null>(null);
  const [writing, setWriting] = useState<Writing | null>(null);
  const [checking, setChecking] = useState(false);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [openId, setOpenId] = useState(focus?.draft_id ?? '');
  const [show, setShow] = useState<Show>('all');

  const load = () => api.drafts().then(setDrafts).catch((e) => setErr(errText(e)));
  useEffect(() => {
    load();
    if (canWrite) api.contentFormats().then(setOptions).catch(() => {});
    if (canWrite && focus?.question_id) api.questions().then((qs) => { // 从别的页面带着问题过来，直接开始写
      const q = qs.find((x) => x.question_id === focus.question_id);
      if (q?.text) setWriting({ question_id: q.question_id, question: q.text, format: focus.format || 'qa', site: focus.site || '' });
    }).catch(() => {});
  }, []);

  const busy = (drafts ?? []).some((d) => BUSY.includes(d.status)); // 有没写完的就接着刷新
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(() => { api.drafts().then(setDrafts).catch(() => undefined); }, POLL_MS);
    return () => clearInterval(t);
  }, [busy]);
  const del = async (d: Draft) => {
    if (!window.confirm(`删除「${d.title || d.question_text || '这篇'}」？可以到回收站恢复。`)) return;
    setErr(''); try { await api.delDraft(d.draft_id); load(); } catch (e) { setErr(errText(e)); }
  };
  const step = (d: Draft): Show => (BUSY.includes(d.status) ? 'writing' : d.status !== 'approved' ? 'stuck' : d.publishable ? 'ready' : 'review');
  const count = (k: Show) => (drafts ?? []).filter((d) => k === 'all' || step(d) === k).length;
  const rows = (drafts ?? []).filter((d) => show === 'all' || step(d) === show);

  return (
    <div>
      <h1 className="page-title">稿子写到哪一步了？</h1>
      <div className="page-sub">只写资料里有的内容。写好后由两个人分别审内容和事实，都通过才能投放。</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      {options && !options.worker_alive && <div className="warn">执行进程没有在运行，写稿会一直排队，请找技术同事启动。</div>}
      <div className="toolbar">
        <Seg label="看哪些" value={show} onChange={setShow} options={SHOWS.map(([k, name]) => [k, <>{name} <small>{count(k)}</small></>])} />
        <span className="toolbar" style={{ margin: '0 0 0 auto' }}>
          <button className="btn" onClick={() => setChecking(true)}>检查别人写的稿</button>
          {canWrite && <button className="btn btn-primary" onClick={() => onNavigate('diagnose')}>挑个问题写</button>}
        </span>
      </div>
      {!drafts ? !err && <div className="empty">正在读取…</div> : !rows.length ? <div className="empty">{drafts.length ? '没有符合的稿' : '还没有稿。到「优化 › 选题」挑一个问题开始写。'}</div> : (
        <div className="table-scroll"><table><thead><tr><th>标题</th><th>类型</th><th>内容审核</th><th>事实审核</th><th>能不能投放</th><th /></tr></thead>
          <tbody>{rows.map((d) => (
            <tr key={d.draft_id} className={d.draft_id === focus?.draft_id ? 'row-focus' : undefined}>
              <td>{d.title || (BUSY.includes(d.status) ? <span className="badge badge-amber">{d.status === 'queued' ? '排队' : d.stage}</span>
                : <span className="muted">{d.status === 'pending_fact' ? '缺资料，没有写' : '没写成'}{d.last_reasons?.length ? `：${d.last_reasons.slice(0, 2).join('；')}` : ''}</span>)}
                <div className="muted">{d.question_text}</div></td>
              <td>{d.kind === 'patch' ? '改页面' : d.kind === 'hub' ? '专题' : FORMAT[d.format || ''] || '新内容'}{d.site && <div className="muted">{options?.sites.find((s) => s.site_id === d.site)?.name}</div>}</td>
              {d.status === 'approved' ? <><td>{reviewBadge(d, 'editor')}</td><td>{reviewBadge(d, 'fact')}</td></> : <><td /><td /></>}
              <td>{d.publishable ? <span className="badge badge-green">可以投放</span> : <span className="muted">{d.block}</span>}</td>
              <td><div className="row-acts" style={{ justifyContent: 'flex-end' }}>
                {(d.status === 'approved' || d.format) && <button className="btn" onClick={() => setOpenId(d.draft_id)}>{d.status === 'approved' ? '查看和审核' : d.status === 'failed' ? '看过程、自己改' : '看过程'}</button>}
                {canWrite && d.question_id && d.format && !BUSY.includes(d.status) && d.question_text && (
                  <button className="btn" onClick={() => setWriting({ question_id: d.question_id!, question: d.question_text!, format: d.format!, site: d.site || '' })}>再写一次</button>)}
                {canWrite && <button className="btn" onClick={() => del(d)}>删除</button>}
              </div></td>
            </tr>))}
          </tbody></table></div>
      )}
      {writing && <WriteModal start={writing} onClose={() => setWriting(null)} onQueued={(r) => { setWriting(null); setErr(''); setMsg(queuedText(r)); load(); }} />}
      {checking && <OutsideCheck onClose={() => setChecking(false)} />}
      {openId && <DraftModal key={openId} id={openId} onClose={() => setOpenId('')} onChanged={load} />}
    </div>
  );
}
