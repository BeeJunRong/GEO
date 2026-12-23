import { useEffect, useRef, useState } from 'react';
import { api, getUser, isWeb, PLATFORMS, questionText, type Cause, type Draft, type DraftDetail, type GenResult, type Pieces, type ReviewKind } from '../api';
import type { Focus } from '../App';
import { usePlatform } from '../usePlatform';

interface Gap { report_id: string; question_id: string; question_text?: string; cause: Cause }
interface Pending { pending_id: string; missing_desc: string }

const KIND: Record<ReviewKind, { label: string; hint: string; roles: string[] }> = {
  editor: { label: '内容审核', hint: '读起来通不通顺，有没有夸大', roles: ['admin', 'editor'] },
  fact: { label: '事实审核', hint: '数字、价格、参数和资料对不对得上', roles: ['admin', 'fact_reviewer'] },
};
const KINDS = Object.keys(KIND) as ReviewKind[];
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

  const isPatch = d?.kind === 'patch';
  const rows = d?.rows.filter((r) => all || !isPatch || r.changed) || [];
  const same = d?.rows.filter((r) => !r.changed).length || 0;

  return (
    <div className="modal-mask" onClick={() => !form && onClose()}>
      <div className="modal modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">{isPatch ? '改自己的页面' : '新内容'}{d?.question_text && `：${d.question_text}`}</div>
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

          {form ? <>
            <h3>修改内容</h3>
            <div style={{ display: 'grid', gap: 10 }}>
              <label className="muted">标题<input style={{ width: '100%', borderRadius: 12 }} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
              <label className="muted">摘要<textarea rows={2} value={form.summary} onChange={(e) => setForm({ ...form, summary: e.target.value })} /></label>
              <label className="muted">正文（两段之间空一行）<textarea rows={14} value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} /></label>
            </div>
            <div className="toolbar" style={{ margin: '10px 0 0' }}>
              <button className="btn btn-primary" disabled={busy} onClick={save}>保存</button>
              <button className="btn" disabled={busy} onClick={() => setForm(null)}>不改了</button>
              <span className="muted">保存后两项审核要重新做。数字必须在引用的事实里。</span>
            </div>
          </> : <>
            <h3>{isPatch ? '改前和改后' : '全文'}</h3>
            <table className="diff">
              {isPatch && <thead><tr><th>改前</th><th>改后</th></tr></thead>}
              <tbody>{rows.map((r, i) => (
                <tr key={i}>
                  {isPatch && <td><div className="where">{r.where}</div>{side(r.before, 'del')}</td>}
                  <td><div className="where">{r.where}</div>{isPatch ? side(r.after, 'ins') : r.after.map(([t]) => t)}</td>
                </tr>))}
              </tbody>
            </table>
            <div className="toolbar" style={{ margin: '10px 0 0' }}>
              {isPatch && same > 0 && <button className="btn" onClick={() => setAll(!all)}>{all ? '只看改动' : `显示没改的 ${same} 处`}</button>}
              {KIND.editor.roles.includes(role) && d.status === 'approved' && (
                <button className="btn" onClick={() => setForm({ title: d.title || '', summary: d.summary || '', body: d.body_paragraphs.join('\n\n') })}>修改内容</button>
              )}
            </div>
          </>}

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
            {d.publishable ? '两项审核都通过了，可以去「投放登记」。' : `还不能投放：${d.block}。`}
          </div>
        </>}
        <div style={{ marginTop: 14, textAlign: 'right' }}><button className="btn" onClick={onClose}>关闭</button></div>
      </div>
    </div>
  );
}

export default function Content({ focus }: { focus: Focus | null }) {
  const role = getUser()?.role || '';
  const canWrite = ['admin', 'editor'].includes(role);
  const canView = canWrite || role === 'fact_reviewer';
  const canPending = role !== 'editor'; // 待补事实归运营、审核员和标注员处理

  const [gaps, setGaps] = useState<Gap[]>([]);
  const [platform, setPlatform] = usePlatform(focus?.platform);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [pending, setPending] = useState<Pending[]>([]);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState('');
  const [openId, setOpenId] = useState('');
  const [all, setAll] = useState(false);

  const mine = (g: Gap) => g.question_id === focus?.question_id; // 从「去哪发」带来的问题，排到最前
  const shown = useRef('');
  shown.current = platform;
  const load = () => {
    const fail = (e: unknown) => setErr(errText(e));
    if (canWrite) api.gaps('formal', platform).then((gs: Gap[]) => { // 换了平台，之前的结果就不要了
      if (shown.current === platform) setGaps([...gs].sort((a, b) => +mine(b) - +mine(a) || +b.cause.patchable - +a.cause.patchable));
    }).catch(fail);
    if (canView) api.drafts().then(setDrafts).catch(fail);
    if (canPending) api.pending().then(setPending).catch(fail);
  };
  useEffect(load, [platform]);

  const write = async (gapId: string, fn: (id: string) => Promise<GenResult>) => {
    setErr(''); setMsg(''); setBusy(gapId);
    try {
      const r = await fn(gapId);
      if (r.draft_id && r.status === 'approved') setOpenId(r.draft_id);
      const why = r.message || r.reasons.join('；');
      if (why) setMsg(r.status === 'approved' ? `已改好一部分。${why}，已记到待补事实。`
        : r.status === 'pending_fact' ? `没有写成：${why}。已记到待补事实。` : why);
      load();
    } catch (e) { setErr(errText(e)); } finally { setBusy(''); }
  };
  const del = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); load(); } catch (e) { setErr(errText(e)); } };

  return (
    <div>
      <h1 className="page-title">内容生成</h1>
      <div className="page-sub">只写资料里有的内容。写好后由两个人分别审内容和事实，都通过才能投放。</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="card" style={{ marginBottom: 14 }}>{msg}</div>}

      {canWrite && <>
        <h2>要处理的问题</h2>
        <div className="toolbar">
          <select aria-label="AI 平台" value={platform} onChange={(e) => { setPlatform(e.target.value); setGaps([]); }}>
            {PLATFORMS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
        </div>
        {focus && gaps.length > 0 && <div className={gaps.some(mine) ? 'ok' : 'warn'}>{gaps.some(mine)
          ? '从「去哪发」带来的问题排在最前，点「写一篇新的」开始写。' : '从「去哪发」带来的问题，在这个平台最近一次诊断里没有缺口。换一个平台看，或者先重新诊断。'}</div>}
        {gaps.length === 0 ? <div className="empty">这个平台还没有诊断过，或者最近一次没有缺口</div> : (
          <table><thead><tr><th>问题</th><th>没被引用的原因</th><th>怎么办</th><th /></tr></thead>
            <tbody>{gaps.slice(0, all ? undefined : 20).map((g) => (
              <tr key={g.report_id} className={mine(g) ? 'row-focus' : undefined}>
                <td>{questionText(g.question_id, g.question_text)}</td>
                <td>{g.cause.label}</td>
                <td className="muted">{g.cause.advice}</td>
                <td><div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                  {g.cause.patchable && g.question_text && <button className="btn btn-primary" disabled={!!busy} onClick={() => write(g.report_id, api.patchContent)}>
                    {busy === g.report_id ? '正在写…' : '只改这一段'}</button>}
                  {g.question_text && <button className="btn" disabled={!!busy} onClick={() => write(g.report_id, api.genContent)}>
                    {busy === g.report_id && !g.cause.patchable ? '正在写…' : '写一篇新的'}</button>}
                </div></td>
              </tr>))}
            </tbody></table>
        )}
        {gaps.length > 20 && !all && <button className="btn" style={{ marginTop: 10 }} onClick={() => setAll(true)}>显示全部 {gaps.length} 个</button>}
      </>}

      {canView && <>
        <h2>写好的内容</h2>
        {drafts.length === 0 ? <div className="empty">还没有内容</div> : (
          <table><thead><tr><th>标题</th><th>针对的问题</th><th>类型</th><th>内容审核</th><th>事实审核</th><th>能不能投放</th><th /></tr></thead>
            <tbody>{drafts.map((d) => (
              <tr key={d.draft_id}>
                <td>{d.title || <span className="muted">没有写成{d.last_reasons?.length ? `：${d.last_reasons.join('；')}` : ''}</span>}</td>
                <td className="muted">{d.question_text || ''}</td>
                <td>{d.kind === 'patch' ? '改页面' : '新内容'}</td>
                {d.status === 'approved' ? <><td>{reviewBadge(d, 'editor')}</td><td>{reviewBadge(d, 'fact')}</td></> : <><td /><td /></>}
                <td>{d.publishable ? <span className="badge badge-green">可以投放</span> : <span className="muted">{d.block}</span>}</td>
                <td><div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                  {d.status === 'approved' && <button className="btn" onClick={() => setOpenId(d.draft_id)}>查看和审核</button>}
                  {canWrite && <button className="btn" onClick={() => del(() => api.delDraft(d.draft_id))}>删除</button>}
                </div></td>
              </tr>))}
            </tbody></table>
        )}
      </>}

      {canPending && <>
        <h2>待补事实</h2>
        {pending.length === 0 ? <div className="empty">没有要补的事实</div> : (
          <table><thead><tr><th>缺什么</th><th /></tr></thead>
            <tbody>{pending.map((p) => (
              <tr key={p.pending_id}><td>{p.missing_desc}</td>
                <td style={{ textAlign: 'right' }}><button className="btn" onClick={() => del(() => api.delPending(p.pending_id))}>删除</button></td></tr>))}
            </tbody></table>
        )}
      </>}

      {openId && <DraftModal key={openId} id={openId} onClose={() => setOpenId('')} onChanged={load} />}
    </div>
  );
}
