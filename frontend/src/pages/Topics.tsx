import { useEffect, useState } from 'react';
import { api, getUser, LAYERS, percent, questionText, type TopicCell, type TopicRow, type TopicsData } from '../api';
import type { Focus, PageKey } from '../App';
import Plans from '../components/Plans';
import WriteModal, { queuedText, type Writing } from '../components/WriteModal';
import { Seg, errText } from '../components/ui';
import Diagnose from './Diagnose';

const STATE: Record<TopicCell['state'], [string, string]> = {
  writing: ['在写', 'badge-blue'], lack: ['缺资料', 'badge-amber'], failed: ['没写成', 'badge-red'],
  review: ['等审核', 'badge-amber'], ready: ['可以发', 'badge-green'], out: ['发了', 'badge-green'],
};
const PAGE = 25;
const MOST = 10; // 和后端 work/batch.py 的 MOST 一致
type Show = 'miss' | 'blank' | 'all';

/** 一个问题一行：AI 提没提到、缺不缺资料、每种稿写了没。空格子点一下就写。 */
function Matrix({ onNavigate }: { onNavigate: (page: PageKey, focus?: Focus) => void }) {
  const role = getUser()?.role ?? '';
  const canWrite = ['admin', 'editor'].includes(role);
  const [data, setData] = useState<TopicsData | null>(null);
  const [show, setShow] = useState<Show>('miss');
  const [find, setFind] = useState('');
  const [all, setAll] = useState(false);
  const [writing, setWriting] = useState<Writing | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [format, setFormat] = useState('qa');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const load = () => { api.topics().then(setData).catch((e) => setErr(errText(e))); };
  useEffect(load, []);
  if (!data) return err ? <div className="error">{err}</div> : <div className="empty">正在读取…</div>;
  if (!data.rows.length) return <div className="empty">还没有定稿的问题，先到「监测 › 问题」出题、定稿。</div>;

  const started = (r: TopicRow) => !!r.published || Object.values(r.drafts).some((d) => d!.state !== 'failed');
  const fits: Record<Show, (r: TopicRow) => boolean> = {
    miss: (r) => !r.branded && !r.control && r.asked > 0 && r.mentioned < r.asked, blank: (r) => !r.branded && !r.control && !started(r), all: () => true };
  const count = (k: Show) => data.rows.filter(fits[k]).length;
  const rows = data.rows.filter(fits[show]).filter((r) => r.text.includes(find.trim()));
  const formats = Object.entries(data.formats);
  const writeAll = async () => {
    setErr(''); setMsg(''); setBusy(true);
    try {
      const r = await api.genMany(picked, format);
      setMsg([r.queued.length ? `${r.queued.length} 篇已经排队，写好以后到「优化 › 稿件」审核。` : '一篇都没有排上。',
        ...r.skipped.map((s) => `跳过「${s.text}」：${s.why}。`)].join(''));
      setPicked([]); load();
    } catch (e) { setErr(errText(e)); }
    setBusy(false);
  };
  const plan = async (r: TopicRow) => {
    setErr(''); setMsg('');
    try {
      const t = await api.addTask({ title: `写：${r.text}`.slice(0, 200), kind: 'write', question_id: r.question_id, assignee: null, due: null, note: '' });
      setMsg(t.reused ? '这个问题已经有没做完的任务了。' : '建好了，到「首页 › 任务」分给谁、定几号前。'); load();
    } catch (e) { setErr(errText(e)); }
  };
  return <>
    {err && <div className="error">{err}</div>}
    {msg && <div className="ok">{msg}</div>}
    <div className="toolbar">
      <Seg label="看哪些" value={show} onChange={(k) => { setShow(k); setAll(false); }} options={[
        ['miss', <>没次次提到 <small>{count('miss')}</small></>], ['blank', <>还没动手 <small>{count('blank')}</small></>], ['all', <>全部 <small>{count('all')}</small></>]]} />
      <input type="search" placeholder="找问题" value={find} onChange={(e) => setFind(e.target.value)} />
    </div>
    {canWrite && <div className="toolbar">
      <span className={picked.length ? undefined : 'muted'}>{picked.length ? `选了 ${picked.length} 题` : `勾选问题可以一起写，一次最多 ${MOST} 题`}</span>
      {picked.length > 0 && <>
        <select aria-label="写哪种稿" value={format} onChange={(e) => setFormat(e.target.value)}>{formats.map(([k, name]) => <option key={k} value={k}>{name}</option>)}</select>
        <button className="btn btn-primary" disabled={busy} onClick={writeAll}>{busy ? '正在排队…' : `一起写 ${picked.length} 篇草稿`}</button>
        <button className="btn" disabled={busy} onClick={() => setPicked([])}>不选了</button>
        <span className="muted">每篇都要调用几次模型，写好后仍然要两个人审</span></>}
    </div>}
    {!rows.length ? <div className="empty">没有符合的问题</div> : <div className="table-scroll"><table className="topic">
      <thead><tr><th>问题</th><th>AI 提到我们</th><th>缺的资料</th>{formats.map(([k, name]) => <th key={k}>{name}</th>)}<th>发出去</th><th>任务</th></tr></thead>
      <tbody>{rows.slice(0, all ? undefined : PAGE).map((r) => (
        <tr key={r.question_id}>
          <td>{canWrite && <input type="checkbox" aria-label={`选中「${r.text}」`} checked={picked.includes(r.question_id)}
                                 disabled={busy || r.control || !r.text || (picked.length >= MOST && !picked.includes(r.question_id))}
                                 onChange={(e) => setPicked(e.target.checked ? [...picked, r.question_id] : picked.filter((x) => x !== r.question_id))} />}
            <strong>{questionText(r.question_id, r.text)}</strong><small className="muted">{LAYERS[r.layer ?? ''] ?? ''}{r.control && '，对照题，不要写'}</small></td>
          <td>{r.asked ? <button className="link" title={data.platforms.filter((p) => r.hits[p.platform]).map((p) => `${p.label} ${r.hits[p.platform][0]}/${r.hits[p.platform][1]}`).join('，')}
                                  onClick={() => onNavigate('answers', { question_id: r.question_id, platform: data.platforms.find((p) => r.hits[p.platform])?.platform })}>{percent({ k: r.mentioned, n: r.asked })} <small>{r.mentioned}/{r.asked}</small></button> : <span className="muted">没测过</span>}</td>
          <td>{r.lacks ? <button className="link" onClick={() => onNavigate('missing')}>{r.lacks} 项</button> : <span className="muted">—</span>}</td>
          {formats.map(([k]) => {
            const d = r.drafts[k];
            return <td key={k}>{d ? <button className={`badge ${STATE[d.state][1]}`} onClick={() => onNavigate('content', { draft_id: d.draft_id })}>{STATE[d.state][0]}</button>
              : canWrite && !r.control && r.text ? <button className="topic-add" aria-label={`给「${r.text}」写${data.formats[k]}`} onClick={() => setWriting({ question_id: r.question_id, question: r.text, format: k, site: '' })}>＋写</button>
                : <span className="muted">—</span>}</td>;
          })}
          <td>{r.published ? `${r.published} 篇` : <span className="muted">—</span>}</td>
          <td>{r.task ? <button className="link" onClick={() => onNavigate('tasks')}>{r.task.assignee ?? '没分人'}{r.task.due && ` ${r.task.due.slice(5)}`}</button>
            : r.control ? <span className="muted">—</span> : <button className="topic-add" onClick={() => plan(r)}>＋任务</button>}</td>
        </tr>))}</tbody></table></div>}
    {rows.length > PAGE && <button className="btn" style={{ marginTop: 12 }} onClick={() => setAll(!all)}>{all ? '收起' : `显示全部 ${rows.length} 个`}</button>}
    <p className="muted" style={{ marginTop: 12 }}>「AI 提到我们」是各家最近一轮合起来，只用来排先后；要看每家自己的，把鼠标停在数字上，或点进去看原话。对照题留着做比较，写了就不能再当对照。</p>
    {canWrite && <Plans kind="write" formats={formats.map(([id, label]) => ({ id, label }))} />}
    {writing && <WriteModal start={writing} onClose={() => setWriting(null)} onQueued={(r) => { setWriting(null); setErr(''); setMsg(queuedText(r)); load(); }} />}
  </>;
}

/** 优化 › 选题。 */
export default function Topics({ focus, onNavigate }: { focus: Focus | null; onNavigate: (page: PageKey, focus?: Focus) => void }) {
  const [view, setView] = useState<'matrix' | 'gaps'>(focus?.question_id ? 'gaps' : 'matrix');
  return (
    <div>
      <h1 className="page-title">哪些问题该补内容？</h1>
      <div className="page-sub">{view === 'matrix' ? '一个问题一行，最该做的在前面。点空格子就能写。' : '一家 AI 一次诊断，逐个查为什么没被引用。能只改一段的，不用重写。'}</div>
      <Seg label="怎么看" value={view} onChange={setView} options={[['matrix', '按问题看'], ['gaps', '查没被引用的原因']]} />
      {view === 'matrix' ? <Matrix onNavigate={onNavigate} /> : <Diagnose focus={focus} onNavigate={onNavigate} />}
    </div>
  );
}
