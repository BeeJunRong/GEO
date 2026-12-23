import { useEffect, useState } from 'react';
import { api, fmtTime, getUser, isWeb, questionText, type PublishKey, type SiteForm, type SiteProfile, type WhereCell, type WhereData, type WherePlatform, type WhereSite } from '../api';
import type { Focus, PageKey } from '../App';

const PUBLISH: Record<PublishKey, [string, string]> = {
  yes: ['能发', 'badge-green'], limited: ['有条件', 'badge-amber'], no: ['不能发', 'badge-red'], unknown: ['没查过', 'badge-gray'],
};
const FORMAT: Record<string, string> = { qa: '问答', compare: '选购对比', product: '产品资料', social: '图文或口播' };
const VERB = { cited: '引用', searched: '搜到' };  // 通义只给搜到的网页，不能写成引用
const TOP = 20;   // 网站汇总先列几个
const PAGES = 3;  // 每个网站先列几篇
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** 网址里的中文解码出来才看得懂；解不开的、带看不见的控制字符的，照原样显示。 */
function readable(url: string) {
  try {
    const s = decodeURI(url);
    return /[\u0000-\u001f\u200b-\u200f\u202a-\u202e\u2066-\u2069]/.test(s) ? url : s;
  } catch { return url; }
}

/** 这个平台为什么没有数据；有数据时返回空。 */
function noData(p: WherePlatform) {
  if (p.state === 'none') return '还没有采过';
  if (p.state === 'partial') return '还没有采完的一轮，采完后再看';
  if (!p.asked) return `第 ${p.round} 轮没有拿到能用的回答`;
  if (!p.known) return `第 ${p.round} 轮的 ${p.asked} 条回答都没有来源信息，看不出${VERB[p.sources]}了哪些网站`;
  return '';
}

function Pages({ pages }: { pages: { url: string; times: number }[] }) {
  const [all, setAll] = useState(false);
  return (
    <div className="where-pages">
      {pages.slice(0, all ? undefined : PAGES).map((p) => (
        <div key={p.url}>{isWeb(p.url) ? <a href={p.url} target="_blank" rel="noopener noreferrer">{readable(p.url)}</a> : p.url}
          <span className="muted">　{p.times} 条回答</span></div>
      ))}
      {pages.length > PAGES && <button className="src-toggle" onClick={() => setAll(!all)}>{all ? '收起' : `显示全部 ${pages.length} 篇`}</button>}
    </div>
  );
}

function CanPublish({ profile }: { profile: SiteProfile | null }) {
  const [label, badge] = PUBLISH[profile?.publish || 'unknown'];
  return <>
    <span className={`badge ${badge}`}>{label}</span>
    {profile?.publish === 'no' ? <div className="muted">只能参考写法</div> : profile?.how && <div className="muted">{profile.how}</div>}
  </>;
}

/** 建议写哪种稿。不能发的不建议。 */
function Formats({ profile }: { profile: SiteProfile | null }) {
  if (profile?.publish === 'no') return null;
  return profile?.formats.length ? <>{profile.formats.map((f) => FORMAT[f]).join('、')}</> : <span className="muted">没填</span>;
}

function Cell({ p, c, sites, onWrite }: { p: WherePlatform; c: WhereCell; sites: Map<string, WhereSite>; onWrite?: (site: SiteProfile) => void }) {
  const verb = VERB[p.sources];
  const why = noData(p) || (!c.asked ? '这一轮没有问这个问题，或者没有拿到回答'
    : !c.known ? `${c.asked} 条回答都没有来源信息，看不出${verb}了哪些网站`
      : !c.sites.length ? `${c.known} 条有来源信息的回答都没有${verb}网站` : '');
  return (
    <div className="where-cell">
      <b>{p.label}</b>
      {c.asked > 0 && <span className="muted">　{c.asked} 条回答，{c.mentioned ? `${c.mentioned} 条提到我们` : '都没有提到我们'}
        {c.known > 0 && c.known < c.asked && `；${c.asked - c.known} 条没有来源信息，没有算进下面的数`}</span>}
      {why ? <div className="muted">{why}。</div> : (
        <div className="table-scroll"><table className="where-table">
          <thead><tr><th>网站</th><th>{verb}过它的回答</th><th>{verb}的文章</th><th>能不能发</th><th>建议稿型</th></tr></thead>
          <tbody>{c.sites.map((s) => {
            const site = sites.get(s.site)!;
            return (
              <tr key={s.site}>
                <td>{site.name}</td>
                <td className="where-num">{s.times} / {c.known}</td>
                <td><Pages pages={s.pages} /></td>
                <td><CanPublish profile={site.profile} /></td>
                <td><Formats profile={site.profile} />
                  {onWrite && c.gap && site.profile && site.profile.publish !== 'no' && (
                    <div><button className="src-toggle" onClick={() => onWrite(site.profile!)}>写一篇发这里</button></div>)}</td>
              </tr>
            );
          })}</tbody>
        </table></div>
      )}
    </div>
  );
}

const BLANK: SiteForm = { name: '', domains: [], publish: 'unknown', how: '', formats: [], ad_label: '', rule_url: '', rule_checked_on: null, owner: '' };

function SiteModal({ site, canEdit, onClose, onSaved, onFail }: { site: WhereSite | null; canEdit: boolean; onClose: () => void; onSaved: () => void; onFail: () => void }) {
  const old = site?.profile;
  const [form, setForm] = useState<SiteForm>(old || { ...BLANK, domains: site ? [site.site] : [] });
  const [domains, setDomains] = useState(form.domains.join('、'));
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const set = (part: Partial<SiteForm>) => setForm({ ...form, ...part });

  const save = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setBusy(true);
    const { name, publish, how, formats, ad_label, rule_url, rule_checked_on, owner } = form;
    const body = { name, publish, how, formats, ad_label, rule_url, rule_checked_on, owner, domains: domains.split(/[,，、\s]+/).filter(Boolean) };
    try { await (old ? api.updSite(old.site_id, { ...body, rev: old.rev }) : api.addSite(body)); onSaved(); }
    catch (x) { setErr(errText(x)); setBusy(false); onFail(); }
  };

  return (
    <div className="modal-mask">
      <form className="modal where-form" onSubmit={save}>
        <div className="modal-head">{old ? `网站资料：${old.name}` : '登记网站'}</div>
        <div className="muted">所有品牌共用这一份，不要写客户的事。</div>
        <fieldset disabled={!canEdit || busy}>
          <label>网站名<input required value={form.name} onChange={(e) => set({ name: e.target.value })} /></label>
          <label>域名（多个用、分隔）<input required placeholder="例如 zhihu.com" value={domains} onChange={(e) => setDomains(e.target.value)} /></label>
          <label>能不能发<select value={form.publish} onChange={(e) => set({ publish: e.target.value as PublishKey })}>
            {Object.entries(PUBLISH).map(([k, [label]]) => <option key={k} value={k}>{label}</option>)}</select></label>
          <label>怎么发<input placeholder="例如 自己的账号、投稿、编辑词条" value={form.how} onChange={(e) => set({ how: e.target.value })} /></label>
          <div>适合的稿型<div className="gold-choice">{Object.entries(FORMAT).map(([k, label]) => (
            <label key={k}><input type="checkbox" checked={form.formats.includes(k)}
              onChange={(e) => set({ formats: e.target.checked ? [...form.formats, k] : form.formats.filter((f) => f !== k) })} />{label}</label>))}</div></div>
          <label>广告标明要求<input value={form.ad_label} onChange={(e) => set({ ad_label: e.target.value })} /></label>
          <label>规则出处的网址<input type="url" placeholder="https://…" value={form.rule_url} onChange={(e) => set({ rule_url: e.target.value })} /></label>
          <label>哪天查的<input type="date" value={form.rule_checked_on || ''} onChange={(e) => set({ rule_checked_on: e.target.value || null })} /></label>
          <label>负责人<input value={form.owner} onChange={(e) => set({ owner: e.target.value })} /></label>
        </fieldset>
        {isWeb(old?.rule_url) && <div><a href={old!.rule_url} target="_blank" rel="noopener noreferrer">打开规则出处</a></div>}
        {old && <div className="muted">{old.updated_at ? `${old.updated_by} ${fmtTime(old.updated_at)} 改过` : '初始内容，还没有人改过'}</div>}
        {err && <div className="error" style={{ marginTop: 14 }}>{err}</div>}
        <div className="row-acts">
          {canEdit && <button className="btn btn-primary" disabled={busy}>保存</button>}
          <button type="button" className="btn" onClick={onClose}>{canEdit ? '取消' : '关闭'}</button>
        </div>
      </form>
    </div>
  );
}

/** 去哪发：每家 AI 引用或搜到了哪些网站和文章，哪些能发。 */
export default function Where({ focus, onNavigate }: { focus: Focus | null; onNavigate: (page: PageKey, focus?: Focus) => void }) {
  const role = getUser()?.role || '';
  const canEdit = ['admin', 'operator'].includes(role);
  const canWrite = ['admin', 'editor'].includes(role);
  const [data, setData] = useState<WhereData | null>(null);
  const [err, setErr] = useState('');
  const [all, setAll] = useState(false);
  const [open, setOpen] = useState<string[]>(focus?.question_id ? [focus.question_id] : []);
  const [editing, setEditing] = useState<WhereSite | 'new' | null>(null);

  const load = () => { api.where().then(setData).catch((e) => setErr(errText(e))); };
  useEffect(load, []);
  const loaded = !!data;
  useEffect(() => { if (loaded && focus) document.getElementById(`where-${focus.question_id}`)?.scrollIntoView({ block: 'start' }); }, [loaded]);

  const head = <>
    <h1 className="page-title">AI 看了哪些网站？</h1>
    <div className="page-sub">AI 回答问题时引用或搜到了哪些网站和文章。先看哪里能发，再去写稿。</div>
    {err && <div className="error">{err}</div>}
  </>;
  if (!data) return <div>{head}{!err && <div className="empty">正在读取…</div>}</div>;

  const { platforms, questions } = data;
  const sites = new Map(data.sites.map((s) => [s.site, s]));
  const searched = platforms.filter((p) => p.sources === 'searched').map((p) => p.label).join('、');
  const found = data.sites.some((s) => Object.keys(s.times).length);
  const undiagnosed = platforms.filter((p) => p.asked && p.diagnosed_round !== p.round);

  /** 能写稿的平台；写不了时说明原因。先挑没有提到我们的平台。 */
  const writing = (q: WhereData['questions'][number]): { platform?: string; why?: string } => {
    const gaps = platforms.filter((p) => q.platforms[p.platform].gap);
    const best = gaps.find((p) => q.platforms[p.platform].asked && !q.platforms[p.platform].mentioned) || gaps[0];
    if (!q.text) return { why: '问题已经找不到了' };
    if (best) return { platform: best.platform };
    if (!platforms.some((p) => q.platforms[p.platform].asked)) return { why: '还没有回答，先去采集' };
    if (undiagnosed.some((p) => q.platforms[p.platform].asked)) return { why: '先做诊断才能写稿' };
    return { why: '最近一次诊断没有发现缺口' };
  };

  return (
    <div>
      {head}
      <div className="card where-status">
        {platforms.map((p) => <div key={p.platform}><b>{p.label}</b>　{noData(p) || `第 ${p.round} 轮，${p.asked} 条回答，${p.known} 条有来源信息`}{!!p.whose && !!(p.whose.own + p.whose.article + p.whose.rival) && <span className="muted">。其中 {p.whose.own} 条{VERB[p.sources]}了我们官网，{p.whose.article} 条{VERB[p.sources]}了我们发的文章，{p.whose.rival} 条{VERB[p.sources]}了竞品官网</span>}</div>)}
        <div className="muted">每家 AI 各看自己最近采完的一轮，不同 AI 的数不能比较，也不能相加。{searched && `${searched}只给搜到的网页，搜到不等于回答引用了它。`}</div>
      </div>
      {undiagnosed.length > 0 && <div className="warn">
        {undiagnosed.map((p) => `${p.label}第 ${p.round} 轮`).join('、')}还没有诊断，查不出缺口就不能写稿。请运营或管理员到「报告 › 诊断报告」选这个平台，点「重新打分并出报表」，会一起做诊断。
      </div>}

      <h2>来源网站</h2>
      {!found && <div className="empty" style={{ marginBottom: 14 }}>还没有查到来源网站，原因见上面每家 AI 的说明。下面是已经登记的网站。</div>}
      <div className="table-scroll"><table className="where-table">
        <thead><tr><th>网站</th>{platforms.map((p) => <th key={p.platform}>{p.label}<div>{VERB[p.sources]}过</div></th>)}<th>能不能发</th><th>适合的稿型</th><th /></tr></thead>
        <tbody>{data.sites.slice(0, all ? undefined : TOP).map((s) => (
          <tr key={s.site}>
            <td>{s.name}{s.owner && <span className={`badge ${s.owner.kind === 'rival' ? 'badge-amber' : 'badge-green'}`} style={{ marginLeft: 6 }}>{s.owner.name}</span>}{s.profile && <div className="muted">{s.profile.domains.join('、')}</div>}</td>
            {platforms.map((p) => <td key={p.platform} className="where-num">{p.known ? `${s.times[p.platform] || 0} / ${p.known}` : '—'}</td>)}
            <td><CanPublish profile={s.profile} /></td>
            <td><Formats profile={s.profile} /></td>
            <td className="where-num">{(canEdit || s.profile) && <button className="btn" onClick={() => setEditing(s)}>{!canEdit ? '查看' : s.profile ? '修改' : '登记'}</button>}</td>
          </tr>))}
        </tbody>
      </table></div>
      <div className="toolbar" style={{ marginTop: 10 }}>
        {data.sites.length > TOP && <button className="btn" onClick={() => setAll(!all)}>{all ? '收起' : `显示全部 ${data.sites.length} 个`}</button>}
        {canEdit && <button className="btn" onClick={() => setEditing('new')}>登记别的网站</button>}
        <span className="muted">「3 / 10」是 10 条有来源信息的回答里，有 3 条引用（或搜到）过它。每家 AI 各按自己的次数排，再轮流往下列，不加在一起排。</span>
      </div>

      <h2>按问题看</h2>
      <div className="muted" style={{ marginBottom: 12 }}>没有提到我们的排在前面。同一个问题只问过一两次的，只能参考。{!canWrite && '写稿由编辑或管理员来做。'}</div>
      {!questions.length && <div className="empty">正式题库里还没有问题，先到「监测 › 问题」加题。</div>}
      {questions.map((q) => {
        const cells = platforms.map((p) => q.platforms[p.platform]);
        const asked = cells.some((c) => c.asked), hit = cells.some((c) => c.mentioned);
        const full = cells.every((c) => c.mentioned === c.asked);
        const [label, badge] = !asked ? ['还没有回答', 'badge-gray'] : !hit ? ['没有提到我们', 'badge-red'] : full ? ['都提到了', 'badge-green'] : ['有时提到', 'badge-amber'];
        const shown = open.includes(q.question_id);
        const { platform, why } = writing(q);
        return (
          <div key={q.question_id} id={`where-${q.question_id}`} className="card where-q">
            <div className="where-q-head">
              <button className="where-q-title" aria-expanded={shown} onClick={() => setOpen(shown ? open.filter((x) => x !== q.question_id) : [...open, q.question_id])}>
                {shown ? '▾' : '▸'} {questionText(q.question_id, q.text)}</button>
              <span className={`badge ${badge}`}>{label}</span>
              {why && <span className="muted">{why}</span>}
              <button className="btn btn-primary" disabled={!canWrite || !platform} title={!canWrite ? '写稿由编辑或管理员来做' : why}
                      onClick={() => onNavigate('content', { question_id: q.question_id, platform })}>去写稿</button>
            </div>
            {shown && platforms.map((p, i) => <Cell key={p.platform} p={p} c={cells[i]} sites={sites} onWrite={canWrite && q.text
              ? (s) => onNavigate('content', { question_id: q.question_id, platform: p.platform, site: s.site_id, format: s.formats[0] }) : undefined} />)}
          </div>
        );
      })}

      {editing && <SiteModal site={editing === 'new' ? null : editing} canEdit={canEdit} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); load(); }} onFail={load} />}
    </div>
  );
}
