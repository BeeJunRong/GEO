import { today } from './Tasks';
import { useEffect, useState } from 'react';
import {
  api, fmtTime, getUser, type PublishBoard, type PublishDraft, type PublishInfo, type PublishPackage, type PublishResult, type PublishStatus,
  type PublishTask, type SuggestedLink,
} from '../api';
import ChannelAccounts, { WAY } from '../components/ChannelAccounts';
import BrowserHelper from '../components/BrowserHelper';
import CopyField from '../components/CopyField';
import LinkPool from '../components/LinkPool';
import Pic from '../components/Pic';
import StaleArticles from '../components/StaleArticles';
import type { Focus, PageKey } from '../App';

interface Rec { record_id: string; draft_id: string; channel: string; published_url: string; published_at: string; owner: string }

const MAX_LINKS = 6; // 和后端 publish/links.py 的 PER_ARTICLE 一致
const EMPTY = { draft_id: '', channel: '', published_url: '', owner: '' };
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const BADGE: Record<PublishStatus, string> = {
  waiting: 'badge-gray', sending: 'badge-blue', draft_box: 'badge-amber', in_review: 'badge-blue', published: 'badge-green',
  failed: 'badge-red', unknown: 'badge-red', cancelled: 'badge-gray', withdrawn: 'badge-gray',
};
const resultLabel = (t: PublishTask, r: PublishResult) => ({
  published: t.status === 'published' ? '改网址' : '已发出，填网址',
  not_sent: t.status === 'unknown' ? '没发出，重新发' : '重新发',
  rejected: '平台没通过', cancelled: '不发了',
}[r]);
const AI_LABEL = { text: '在正文最后写明', platform: '用平台的声明功能', both: '两样都做' };
const infoText = (i: PublishInfo) =>
  [i.is_ad ? '标「广告」' : '不标广告', i.ai_used ? `用了 AI，${AI_LABEL[i.ai_label || 'text']}` : '没用 AI', i.cover_url ? '有封面图' : '没有封面图',
    ...(i.categories?.length ? [`分类：${i.categories.join('、')}`] : []), ...(i.tags?.length ? [`标签：${i.tags.join('、')}`] : [])].join('；');
const names = (s: string) => [...new Set(s.split(/[,，、;；]/).map((x) => x.trim()).filter(Boolean))];

/** 发一篇：先选标识，再选发到哪些账号。 */
function SendModal({ d, board, onClose, onChanged }: { d: PublishDraft; board: PublishBoard; onClose: () => void; onChanged: () => Promise<void> }) {
  const [ad, setAd] = useState<boolean | null>(d.info?.is_ad ?? null);
  const [ai, setAi] = useState<boolean | null>(d.info?.ai_used ?? null);
  const [label, setLabel] = useState<PublishInfo['ai_label']>(d.info?.ai_label ?? null);
  const [cover, setCover] = useState(d.info?.cover_url || '');
  const [cats, setCats] = useState((d.info?.categories ?? []).join('，'));
  const [tags, setTags] = useState((d.info?.tags ?? []).join('，'));
  const [picked, setPicked] = useState<string[]>([]);
  const [day, setDay] = useState('');
  const [links, setLinks] = useState<SuggestedLink[] | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const saved = !!d.info && d.info.is_ad === ad && d.info.ai_used === ai && d.info.cover_url === cover.trim() && (!ai || d.info.ai_label === label)
    && names(cats).join() === (d.info.categories ?? []).join() && names(tags).join() === (d.info.tags ?? []).join();

  const toSite = (id: string) => !!board.platforms.find((p) => p.key === board.accounts.find((a) => a.account_id === id)?.platform)?.takes_links;
  const wantsLinks = picked.some(toSite);
  useEffect(() => {
    if (wantsLinks && !links) api.linksFor(d.draft_id).then((r) => setLinks(r.links)).catch((e) => setErr(errText(e)));
  }, [wantsLinks]);

  const save = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setMsg(''); setBusy(true);
    try {
      if (ad === null || ai === null) throw new Error('广告和 AI 两项都要选');
      await api.savePublishInfo(d.draft_id, { rev: d.rev, is_ad: ad, ai_used: ai, ai_label: ai ? label : null, cover_url: cover.trim(), categories: names(cats), tags: names(tags) });
      await onChanged();
    } catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  };
  const send = async () => {
    setErr(''); setMsg(''); setBusy(true);
    const failed: string[] = [];
    let n = 0;
    for (const id of picked) {
      try { await api.addPublishTask(d.draft_id, d.rev, id, day || null, toSite(id) ? chosen : []); n += 1; }
      catch (x) { failed.push(`${board.accounts.find((a) => a.account_id === id)?.name}：${errText(x)}`); }
    }
    setPicked([]); setErr(failed.join('；')); setMsg(n ? `已经加进下面的列表，${n} 个账号` : '');
    await onChanged(); setBusy(false);
  };
  const cannot = (id: string, enabled: boolean) => {
    const had = board.tasks.find((t) => t.draft_id === d.draft_id && t.rev === d.rev && t.account_id === id && !['cancelled', 'withdrawn'].includes(t.status));
    return had ? `已经有一条了，${had.status_label}` : !enabled ? '账号没有启用' : d.not_for[id] || '';
  };
  const up = (id: string) => board.tasks.some((t) => t.draft_id === d.draft_id && t.account_id === id && t.rev < d.rev && t.can_withdraw);
  const pick = (name: string, value: boolean | null, set: (v: boolean) => void, yes: string, no: string, noOff = false) => (
    <div className="gold-choice">
      <label><input type="radio" name={name} required checked={value === true} onChange={() => set(true)} />{yes}</label>　
      <label><input type="radio" name={name} disabled={noOff} checked={value === false} onChange={() => set(false)} />{no}</label>
    </div>);

  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">发布：{d.title}</div>
        {err && <div className="error">{err}</div>}
        {msg && <div className="ok">{msg}</div>}
        <h3>一、先选标识</h3>
        <form className="fact-edit" onSubmit={save}>
          <div>要不要标「广告」？带购买链接、推销商品的要标，标了会在正文第一行写上「广告」
            {pick('ad', ad, setAd, '要', '不要')}</div>
          <div>有没有用 AI 参与写？{d.by_ai && <span className="muted">这篇是系统写的，只能选「用了」</span>}
            {pick('ai', ai, setAi, '用了', '没用', d.by_ai)}</div>
          {ai && <label>怎么标识
            <select required value={label || ''} onChange={(e) => setLabel((e.target.value || null) as PublishInfo['ai_label'])}>
              <option value="">选一种</option>
              {Object.entries(AI_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select></label>}
          <label>封面图网址（公众号必须有；百家号没有就进草稿箱；发到官网会一起传上去）
            <input type="url" placeholder="https://…" value={cover} onChange={(e) => setCover(e.target.value)} /></label>
          {board.accounts.some((a) => toSite(a.account_id)) && <>
            <label>官网上的分类，可以不填，几个用逗号隔开（要和网站上的名字一样）
              <input placeholder="例如：行业资讯" value={cats} onChange={(e) => setCats(e.target.value)} /></label>
            <label>官网上的标签，可以不填，几个用逗号隔开（网站上没有的会新建）
              <input placeholder="例如：保温杯，选购" value={tags} onChange={(e) => setTags(e.target.value)} /></label></>}
          <div><button className="btn btn-primary" disabled={busy || saved}>{saved ? '已保存' : '保存'}</button></div>
        </form>
        <h3>二、发到哪些账号</h3>
        {!saved ? <div className="muted">先保存上面的选择</div> : <>
          {board.accounts.map((a) => {
            const why = cannot(a.account_id, a.enabled);
            const p = board.platforms.find((x) => x.key === a.platform);
            return <div key={a.account_id}><label className="gold-choice">
              <input type="checkbox" disabled={!!why || busy} checked={picked.includes(a.account_id)}
                     onChange={(e) => setPicked(e.target.checked ? [...picked, a.account_id] : picked.filter((x) => x !== a.account_id))} />
              {a.platform_label}：{a.name}<span className="muted">（{why || (p && WAY[p.way])}{!why && up(a.account_id) && (p?.updates ? '；网站上有以前的一版，会改原来那一篇' : '；平台上还有以前的一版')}）</span>{!why && d.pictures > 0 && p?.way !== 'manual' && !p?.takes_pictures && <span className="muted">这里的接口不收配图，{d.pictures} 张配图要到后台自己插</span>}</label></div>;
          })}
          {board.accounts.length === 0 && <div className="muted">还没有渠道账号，由运营新建</div>}
          {wantsLinks && <fieldset className="link-pick"><legend>官网文章后面附上「相关阅读」（可以不选，最多 {MAX_LINKS} 条）</legend>
            {!links ? <span className="muted">正在读取…</span> : !links.length ? <span className="muted">链接库里还没有能用的链接，到本页最下面加</span>
              : links.map((x) => <label key={x.link_id}>
                <input type="checkbox" checked={chosen.includes(x.link_id)} disabled={busy || (!chosen.includes(x.link_id) && chosen.length >= MAX_LINKS)}
                       onChange={(e) => setChosen(e.target.checked ? [...chosen, x.link_id] : chosen.filter((y) => y !== x.link_id))} />
                <span>{x.title}{x.hits.length > 0 && <span className="muted">　对得上：{x.hits.join('、')}</span>}{x.state === 'unsure' && <span className="muted">　没查清能不能打开</span>}</span></label>)}
          </fieldset>}
          <div className="toolbar" style={{ marginTop: 10 }}>
            <label>哪天发 <input type="date" min={today()} value={day} onChange={(e) => setDay(e.target.value)} /></label>
            <button className="btn btn-primary" disabled={!picked.length || busy} onClick={send}>{day ? '排好' : '马上发'}</button>
            <span className="muted">标着「系统发」的会直接发出去，收不回来</span>
          </div>
        </>}
        <div style={{ textAlign: 'right' }}><button className="btn" onClick={onClose}>关闭</button></div>
      </div>
    </div>
  );
}

/** 填结果，或者看备稿。 */
function TaskModal({ t, act, onClose, onDone }: { t: PublishTask; act: PublishResult | 'copy'; onClose: () => void; onDone: () => void }) {
  const [p, setP] = useState<PublishPackage | null>(null);
  const [text, setText] = useState(act === 'published' ? t.published_url || '' : '');
  const [err, setErr] = useState('');
  useEffect(() => { if (act === 'copy') api.publishPackage(t.task_id).then(setP).catch((e) => setErr(errText(e))); }, []);
  const result: PublishResult = act === 'copy' ? 'published' : act;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setErr('');
    try { await api.publishResult(t.task_id, result, result === 'published' ? text : '', result === 'rejected' ? text : ''); onDone(); }
    catch (x) { setErr(errText(x)); }
  };
  const size = (n: number, max: number | null) => `${n} 字${max ? `，平台最多 ${max} 字` : ''}`;
  return (
    <div className="modal-mask" onClick={onClose}>
      <div className={act === 'copy' ? 'modal modal-wide' : 'modal'} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">{act === 'copy' ? '复制去发' : resultLabel(t, act)}：{t.platform_label} {t.account}</div>
        {err && <div className="error">{err}</div>}
        {act === 'copy' && !p && !err && <div className="muted">正在读取…</div>}
        {p && <>
          {p.warnings.map((w) => <div key={w} className="warn">{w}</div>)}
          <CopyField name="标题" text={p.title} rows={1} note={size(p.title_len, p.title_max)} />
          <CopyField name="正文" text={p.body} rows={12} note={size(p.body_len, p.body_max)} />
          {p.summary && <CopyField name="摘要" text={p.summary} rows={2} note="平台要填摘要时用" />}
          {p.images.length > 0 && <><h3>配图</h3><div className="pics">{p.images.map((x) => <figure key={x.picture_id}><Pic id={x.picture_id} note={x.note} />
            <figcaption>{x.note}<div className="muted">放在第 {x.after} 段后面。右键点图，选「图片另存为」</div></figcaption></figure>)}</div></>}
          {p.limit_note && <div className="muted">字数上限：{p.limit_note}，以平台页面为准</div>}
          <h3>发之前和发之后要做的</h3>
          <ol>{p.todo.map((x) => <li key={x}>{x}</li>)}</ol>
        </>}
        {(act !== 'copy' || p) && <form className="fact-edit" onSubmit={submit}>
          {result === 'published' && <label>读者能打开的网址<input required type="url" placeholder="https://…" value={text} onChange={(e) => setText(e.target.value)} /></label>}
          {result === 'rejected' && <label>平台说的原因<input required value={text} onChange={(e) => setText(e.target.value)} /></label>}
          {result === 'not_sent' && <div>{t.status === 'unknown' ? '请先到平台后台看过，确认没有这篇，草稿箱里也没有。确认后系统会再发一次；看错了就会发两遍。'
            : '处理好原因以后再发。系统会先重新检查一遍审核和事实。'}</div>}
          <div className="row-acts"><button className="btn btn-primary">{act === 'copy' ? '已发出，保存网址' : '确定'}</button>
            <button type="button" className="btn" onClick={onClose}>{act === 'copy' ? '关闭' : '取消'}</button></div>
        </form>}
        {act === 'copy' && !p && err && <div style={{ textAlign: 'right' }}><button className="btn" onClick={onClose}>关闭</button></div>}
      </div>
    </div>
  );
}

/** 自己网站上发的，由人登记。 */
function OwnSite({ drafts, list, onChanged }: { drafts: PublishDraft[]; list: Rec[]; onChanged: () => void }) {
  const [form, setForm] = useState(EMPTY);
  const [err, setErr] = useState('');
  const ready = drafts.filter((d) => !d.block && d.info);
  const act = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); onChanged(); } catch (e) { setErr(errText(e)); } };
  const submit = (e: React.FormEvent) => { e.preventDefault(); act(async () => { await api.publish(form); setForm(EMPTY); }); };
  return <>
    <h2>投放登记</h2>
    <p className="muted">上面标成「已发布」的会自动登记。自己在网站后台发的，在这里登记网址，也要先选好标识。</p>
    {err && <div className="error">{err}</div>}
    <form className="toolbar" onSubmit={submit}>
      <select aria-label="内容" required style={{ maxWidth: 320 }} value={form.draft_id} onChange={(e) => setForm({ ...form, draft_id: e.target.value })}>
        <option value="">{ready.length ? '选择内容' : '还没有审核通过、选好标识的内容'}</option>
        {ready.map((d) => <option key={d.draft_id} value={d.draft_id}>{d.title}</option>)}
      </select>
      <input aria-label="渠道" required placeholder="发在哪里，例如官网" value={form.channel} onChange={(e) => setForm({ ...form, channel: e.target.value })} />
      <input aria-label="网址" required type="url" placeholder="发布后的网址，https://…" style={{ minWidth: 220 }} value={form.published_url} onChange={(e) => setForm({ ...form, published_url: e.target.value })} />
      <input aria-label="负责人" required placeholder="负责人" value={form.owner} onChange={(e) => setForm({ ...form, owner: e.target.value })} />
      <button className="btn btn-primary">登记</button>
    </form>
    {list.length === 0 ? <div className="empty">还没有登记过</div> : (
      <div className="table-scroll"><table><thead><tr><th>内容</th><th>发在哪里</th><th>网址</th><th>负责人</th><th /></tr></thead>
        <tbody>{list.map((r) => (
          <tr key={r.record_id}>
            <td>{drafts.find((d) => d.draft_id === r.draft_id)?.title || r.draft_id}</td><td>{r.channel}</td>
            <td className="muted" style={{ overflowWrap: 'anywhere' }}>{r.published_url}</td><td>{r.owner}</td>
            <td style={{ textAlign: 'right' }}><button className="btn" onClick={() => act(() => api.delPublish(r.record_id))}>删除</button></td>
          </tr>))}
        </tbody></table></div>
    )}
  </>;
}

/** 撤下发过的文章。自己的官网系统去撤，别的平台人删掉以后回来登记。 */
function WithdrawModal({ t, bySystem, onClose, onDone }: { t: PublishTask; bySystem: boolean; onClose: () => void; onDone: () => void }) {
  const [reason, setReason] = useState('');
  const [byHand, setByHand] = useState(!bySystem);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setBusy(true);
    try { await api.withdrawArticle(t.task_id, reason, byHand); onDone(); } catch (x) { setErr(errText(x)); setBusy(false); }
  };
  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">撤下：{t.title}</div>
        {err && <div className="error">{err}</div>}
        <form className="fact-edit" onSubmit={submit}>
          <div className="muted">{t.platform_label}「{t.account}」。撤下以后读者打不开这个网址。发过的原文、审核和标识都留着备查。</div>
          {bySystem && <div>
            <label><input type="radio" name="how" checked={!byHand} onChange={() => setByHand(false)} />由系统去网站上撤（WordPress 会放进网站的回收站）</label><br />
            <label><input type="radio" name="how" checked={byHand} onChange={() => setByHand(true)} />已经自己删掉了，只登记</label></div>}
          {!bySystem && <div className="warn">这个平台不能从这里撤。先到平台后台删掉，确认打不开了，再点下面的按钮登记。</div>}
          <label>为什么撤下<input required maxLength={500} placeholder="例如：价格过期了" value={reason} onChange={(e) => setReason(e.target.value)} /></label>
          <div className="row-acts"><button className="btn btn-primary" disabled={busy}>{byHand ? '已经删掉了，登记' : '撤下'}</button>
            <button type="button" className="btn" onClick={onClose}>取消</button></div>
        </form>
      </div>
    </div>
  );
}

export default function Publish({ onNavigate }: { onNavigate: (page: PageKey, focus?: Focus) => void }) {
  const role = getUser()?.role || '';
  const canSend = ['admin', 'editor'].includes(role);
  const canEdit = ['admin', 'operator'].includes(role);
  const [board, setBoard] = useState<PublishBoard | null>(null);
  const [list, setList] = useState<Rec[]>([]);
  const [draftId, setDraftId] = useState('');
  const [open, setOpen] = useState<{ t: PublishTask; act: PublishResult | 'copy' } | null>(null);
  const [away, setAway] = useState<PublishTask | null>(null);  // 正要撤下的那一篇
  const [err, setErr] = useState('');

  const load = async () => {
    try {
      setBoard(await api.publishBoard());
      if (canSend) setList(await api.publishList());
      setErr('');
    } catch (e) { setErr(errText(e)); }
  };
  useEffect(() => { load(); }, []);
  const running = board?.tasks.some((t) => t.next.who === '系统') || false;  // 系统正在处理的，隔一会儿看一次
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(load, 10_000);
    return () => clearInterval(timer);
  }, [running]);

  const cancel = async (t: PublishTask) => { try { await api.publishResult(t.task_id, 'cancelled'); await load(); } catch (e) { setErr(errText(e)); } };
  const now = async (t: PublishTask) => { try { await api.setPublishDay(t.task_id, null); await load(); } catch (e) { setErr(errText(e)); } };
  const draft = board?.drafts.find((d) => d.draft_id === draftId);

  return (
    <div>
      <h1 className="page-title">发到哪里，发了没有？</h1>
      <div className="page-sub">两项审核都通过的稿才能发，发的就是审过的那一版。发出去以后填上网址，才算已发布。</div>
      {err && <div className="error">{err}</div>}
      {!board ? !err && <div className="muted">正在读取…</div> : <>
        {running && !board.worker_alive && <div className="warn">执行进程没有在运行，要系统发的会一直排队。请管理员启动它。</div>}
        <StaleArticles canSend={canSend} onNavigate={onNavigate} />
        <h2>稿件</h2>
        {board.drafts.length === 0 ? <div className="empty">还没有写好的稿，到「优化 › 稿件」里写</div> : (
          <div className="table-scroll"><table><thead><tr><th>内容</th><th>现在</th>{canSend && <th />}</tr></thead>
            <tbody>{board.drafts.map((d) => (
              <tr key={d.draft_id}>
                <td>{d.title}<div className="muted">第 {d.rev} 版{d.question_text && `，${d.question_text}`}</div></td>
                <td>{d.block ? <><span className="badge badge-amber">还不能发</span><div className="muted">{d.block}</div></>
                  : d.info ? <><span className="badge badge-green">可以发</span><div className="muted">{infoText(d.info)}</div>
                    {board.accounts.filter((a) => d.not_for[a.account_id]).map((a) => (
                      <div key={a.account_id} className="muted">不能发到{a.platform_label}「{a.name}」：{d.not_for[a.account_id]}</div>))}</>
                    : <><span className="badge badge-blue">要选标识</span><div className="muted">编辑先选广告和 AI 标识</div></>}</td>
                {canSend && <td style={{ textAlign: 'right' }}>{!d.block && <button className="btn btn-primary" onClick={() => setDraftId(d.draft_id)}>{d.info ? '发布' : '选标识'}</button>}</td>}
              </tr>))}</tbody></table></div>)}
        <h2>发到哪了</h2>
        {board.tasks.length === 0 ? <div className="empty">还没有发过</div> : (
          <div className="table-scroll"><table><thead><tr><th>内容</th><th>账号</th><th>状态</th><th>下一步</th>{canSend && <th />}</tr></thead>
            <tbody>{board.tasks.map((t) => (
              <tr key={t.task_id}>
                <td>{t.title}<div className="muted">第 {t.rev} 版，{fmtTime(t.created_at)} {t.created_by}</div></td>
                <td>{t.platform_label}<div className="muted">{t.account}</div></td>
                <td><span className={`badge ${BADGE[t.status]}`}>{t.status_label}</span>
                  {t.reason && <div className="muted" style={{ overflowWrap: 'anywhere' }}>{t.reason}</div>}
                  {t.published_url && <div style={{ overflowWrap: 'anywhere' }}><a href={t.published_url} target="_blank" rel="noreferrer">{t.published_url}</a></div>}</td>
                <td>{t.next.what && <><b>{t.next.who}</b>：{t.next.what}</>}</td>
                {canSend && <td><div className="row-acts">
                  {t.way === 'manual' && t.status === 'waiting' && <button className="btn btn-primary" onClick={() => setOpen({ t, act: 'copy' })}>复制去发</button>}
                  {t.status === 'waiting' && t.not_before && <button className="btn" onClick={() => now(t)}>不等了，现在就发</button>}
                  {t.choices.map((r) => <button key={r} className="btn" onClick={() => (r === 'cancelled' ? cancel(t) : setOpen({ t, act: r }))}>{resultLabel(t, r)}</button>)}
                  {t.can_withdraw && <button className="btn" onClick={() => setAway(t)}>撤下</button>}
                </div></td>}
              </tr>))}</tbody></table></div>)}
        <ChannelAccounts accounts={board.accounts} platforms={board.platforms} canEdit={canEdit} onChanged={load} />
        {canSend && <BrowserHelper />}
        <LinkPool />
        {canSend && <OwnSite drafts={board.drafts} list={list} onChanged={load} />}
      </>}
      {board && draft && <SendModal d={draft} board={board} onClose={() => setDraftId('')} onChanged={load} />}
      {away && <WithdrawModal t={away} bySystem={!!board?.platforms.find((p) => p.key === board.accounts.find((a) => a.account_id === away.account_id)?.platform)?.updates}
        onClose={() => setAway(null)} onDone={() => { setAway(null); load(); }} />}
      {open && <TaskModal t={open.t} act={open.act} onClose={() => setOpen(null)} onDone={() => { setOpen(null); load(); }} />}
    </div>
  );
}
