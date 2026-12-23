import { useEffect, useRef, useState } from 'react';
import { api, getUser, isWeb, PLATFORMS, questionText, type Cause, type ContentFormats, type Draft, type DraftDetail, type GenResult, type Pieces, type ReviewKind } from '../api';
import type { Focus } from '../App';
import DraftSteps, { Paragraph } from '../components/DraftSteps';
import Evidence from '../components/Evidence';
import { usePlatform } from '../usePlatform';

interface Gap { report_id: string; question_id: string; question_text?: string; cause: Cause }
interface Writing { gap_id: string; question: string; format: string; site: string }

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

/** 选稿型和要发的网站。从「分析 › 来源」带过来的先选好。 */
function WriteModal({ start, options, onClose, onQueued }: { start: Writing; options: ContentFormats; onClose: () => void; onQueued: (r: GenResult) => void }) {
  const [w, setW] = useState(start);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const fits = options.sites.filter((s) => !s.formats.length || s.formats.includes(w.format));
  const others = options.sites.filter((s) => !fits.includes(s));
  const site = options.sites.find((s) => s.site_id === w.site);
  const go = async () => {
    setErr(''); setBusy(true);
    try { onQueued(await api.genContent(w.gap_id, w.format, w.site)); } catch (e) { setErr(errText(e)); setBusy(false); }
  };
  const option = (s: ContentFormats['sites'][number]) => <option key={s.site_id} value={s.site_id}>{s.name}{s.publish === 'unknown' ? '（能不能发还没查过）' : ''}</option>;
  return (
    <div className="modal-mask"><div className="modal">
      <div className="modal-head">写一篇新的：{w.question}</div>
      {err && <div className="error">{err}</div>}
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
      <div className="toolbar" style={{ margin: '14px 0 0', justifyContent: 'flex-end' }}>
        <button className="btn" disabled={busy} onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={busy} onClick={go}>开始写</button>
      </div>
    </div></div>
  );
}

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
  const done = d?.status === 'approved';
  const rows = d?.rows.filter((r) => all || !isPatch || r.changed) || [];
  const same = d?.rows.filter((r) => !r.changed).length || 0;

  return (
    <div className="modal-mask" onClick={() => !form && onClose()}>
      <div className="modal modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">{isPatch ? '改自己的页面' : FORMAT[d?.format || ''] || '新内容'}{d?.question_text && `：${d.question_text}`}</div>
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
            <div className="toolbar" style={{ margin: '10px 0 0' }}>
              {isPatch && same > 0 && <button className="btn" onClick={() => setAll(!all)}>{all ? '只看改动' : `显示没改的 ${same} 处`}</button>}
              {KIND.editor.roles.includes(role) && d.status === 'approved' && (
                <button className="btn" onClick={() => setForm({ title: d.title || '', summary: d.summary || '', body: d.body_paragraphs.join('\n\n') })}>修改内容</button>
              )}
            </div>
          </>}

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

export default function Content({ focus, role: roleProp }: { focus: Focus | null; role?: string }) {
  const role = roleProp ?? getUser()?.role ?? '';
  const canWrite = ['admin', 'editor'].includes(role);
  const canView = canWrite || role === 'fact_reviewer';

  const [gaps, setGaps] = useState<Gap[]>([]);
  const [platform, setPlatform] = usePlatform(focus?.platform);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [options, setOptions] = useState<ContentFormats | null>(null);
  const [writing, setWriting] = useState<Writing | null>(null);
  const [version, setVersion] = useState(0); // 变了就重新读缺证据清单
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState('');
  const [openId, setOpenId] = useState('');
  const [all, setAll] = useState(false);

  const mine = (g: Gap) => g.question_id === focus?.question_id; // 从「分析 › 来源」带来的问题，排到最前
  const shown = useRef('');
  shown.current = platform;
  const load = () => {
    const fail = (e: unknown) => setErr(errText(e));
    if (canWrite) api.gaps('formal', platform).then((gs: Gap[]) => { // 换了平台，之前的结果就不要了
      if (shown.current === platform) setGaps([...gs].sort((a, b) => +mine(b) - +mine(a) || +b.cause.patchable - +a.cause.patchable));
    }).catch(fail);
    if (canView) api.drafts().then(setDrafts).catch(fail);
    if (canWrite) api.contentFormats().then(setOptions).catch(fail);
    setVersion((v) => v + 1);
  };
  useEffect(load, [platform]);

  // 有没写完的就接着刷新；写完了再把缺的资料也读一遍
  const busyDrafts = drafts.filter((d) => BUSY.includes(d.status)).length;
  useEffect(() => {
    if (!busyDrafts) return;
    const t = setInterval(() => {
      api.drafts().then((ds) => {
        setDrafts(ds);
        if (ds.filter((d) => BUSY.includes(d.status)).length < busyDrafts) setVersion((v) => v + 1);
      }).catch(() => undefined); // 偶尔断一次，下次再刷新
    }, POLL_MS);
    return () => clearInterval(t);
  }, [busyDrafts]);

  const start = (g: { report_id: string; question_id: string }, question: string, format?: string, site?: string) => setWriting({
    gap_id: g.report_id, question, format: format || 'qa', site: site || '' });

  const write = async (gapId: string, fn: (id: string) => Promise<GenResult>) => {
    setErr(''); setMsg(''); setBusy(gapId);
    try {
      const r = await fn(gapId);
      if (r.draft_id && r.status === 'approved') setOpenId(r.draft_id);
      const why = r.message || r.reasons.join('；');
      if (why) setMsg(r.status === 'approved' ? `已改好一部分。${why}，已记到缺证据清单。`
        : r.status === 'pending_fact' ? `没有写成：${why}。已记到缺证据清单。` : why);
      load();
    } catch (e) { setErr(errText(e)); } finally { setBusy(''); }
  };
  const del = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); load(); } catch (e) { setErr(errText(e)); } };

  return (
    <div>
      <h1 className="page-title">稿子写到哪一步了？</h1>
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
        {options && !options.worker_alive && <div className="warn">执行进程没有在运行，写稿会一直排队，请找技术同事启动。</div>}
        {focus && gaps.length > 0 && <div className={gaps.some(mine) ? 'ok' : 'warn'}>{gaps.some(mine)
          ? '从「分析 › 来源」带来的问题排在最前，点「写一篇新的」开始写。' : '从「分析 › 来源」带来的问题，在这个平台最近一次诊断里没有缺口。换一个平台看，或者先重新诊断。'}</div>}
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
                  {g.question_text && options && <button className="btn" disabled={!!busy}
                    onClick={() => start(g, g.question_text!, mine(g) ? focus?.format : undefined, mine(g) ? focus?.site : undefined)}>写一篇新的</button>}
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
                <td>{d.title || (BUSY.includes(d.status) ? <span className="badge badge-amber">{d.status === 'queued' ? '排队' : d.stage}</span>
                  : <span className="muted">{d.status === 'pending_fact' ? '缺资料，没有写' : '没写成'}{d.last_reasons?.length ? `：${d.last_reasons.slice(0, 2).join('；')}` : ''}</span>)}</td>
                <td className="muted">{d.question_text || ''}</td>
                <td>{d.kind === 'patch' ? '改页面' : FORMAT[d.format || ''] || '新内容'}{d.site && <div className="muted">{options?.sites.find((s) => s.site_id === d.site)?.name}</div>}</td>
                {d.status === 'approved' ? <><td>{reviewBadge(d, 'editor')}</td><td>{reviewBadge(d, 'fact')}</td></> : <><td /><td /></>}
                <td>{d.publishable ? <span className="badge badge-green">可以投放</span> : <span className="muted">{d.block}</span>}</td>
                <td><div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                  {(d.status === 'approved' || d.format) && <button className="btn" onClick={() => setOpenId(d.draft_id)}>{d.status === 'approved' ? '查看和审核' : d.status === 'failed' ? '看过程、自己改' : '看过程'}</button>}
                  {canWrite && options && d.gap_id && d.format && !BUSY.includes(d.status) && d.question_text && (
                    <button className="btn" onClick={() => start({ report_id: d.gap_id!, question_id: '' }, d.question_text!, d.format, d.site)}>再写一次</button>)}
                  {canWrite && <button className="btn" onClick={() => del(() => api.delDraft(d.draft_id))}>删除</button>}
                </div></td>
              </tr>))}
            </tbody></table>
        )}
      </>}

      <Evidence refresh={version} onRewrite={load} />

      {writing && options && <WriteModal start={writing} options={options} onClose={() => setWriting(null)} onQueued={(r) => {
        setWriting(null); setErr('');
        setMsg(r.status === 'queued' ? '已经排队，进度看下面「写好的内容」。' : `没有写成：${r.message || r.reasons.join('；')}。缺的资料看下面的清单。`);
        load();
      }} />}
      {openId && <DraftModal key={openId} id={openId} onClose={() => setOpenId('')} onChanged={load} />}
    </div>
  );
}
