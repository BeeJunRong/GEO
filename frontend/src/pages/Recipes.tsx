import { useEffect, useState } from 'react';
import { api, fmtTime, type DraftText, type Recipe, type RecipeBoard, type RecipeFormat } from '../api';
import { Paragraph } from '../components/DraftSteps';
import { errText, Seg } from '../components/ui';

const POLL_MS = 5000;
/** 以前那篇照哪一版写的；系统自带的不用说。 */
const before = (version?: string | null) => { const own = version?.match(/自己改的第 \d+ 版/); return own ? `以前写成的（照${own[0]}）` : '以前写成的'; };
const trying = (r?: Recipe | null) => r?.trial?.status === 'queued' || r?.trial?.status === 'running';

function Article({ name, t }: { name: string; t: DraftText }) {
  return <div className="note-box"><div className="muted">{name}</div><b translate="no">{t.title}</b><div className="muted" translate="no">{t.summary}</div>{t.body_paragraphs.map((p, i) => <Paragraph key={i} text={p} />)}</div>;
}

/** 试写的结果。左边是同一个问题以前写成的，右边是照这一版写的。 */
function Trial({ r }: { r: Recipe }) {
  const t = r.trial;
  if (!t) return null;
  if (trying(r)) return <div className="note-box">正在试写「{t.question}」，要几分钟，可以先去忙别的。</div>;
  if (t.status === 'failed') return <div className="warn">试写没有成：{t.reasons?.join('；')}</div>;
  return <>
    <p className="muted">试写的问题：{t.question}{t.at && `，${fmtTime(t.at)}`}{t.model && `，用的是 ${t.model}`}。只给你看效果，不进稿件，也不能发布。</p>
    {t.problems?.length ? <div className="warn">照这样写，下面几处过不了检查。正式写稿时系统会再改，改不好就算没写成：{t.problems.map((p) => <div key={p}>· {p}</div>)}</div>
      : <div className="ok">程序检查和挑毛病都过了</div>}
    {t.advice?.map((a) => <div key={a} className="muted">建议：{a}</div>)}
    <div className="trial-pair">{t.before && <Article name={before(t.before.version)} t={t.before} />}<Article name={`照第 ${r.no} 版写的`} t={t.text!} /></div>
  </>;
}

function Editor({ f, board, onChanged }: { f: RecipeFormat; board: RecipeBoard; onChanged: () => Promise<void> }) {
  const used = f.versions.find((v) => v.in_use) ?? null;
  const [plan, setPlan] = useState((used ?? f.own).plan);
  const [write, setWrite] = useState((used ?? f.own).write);
  const [note, setNote] = useState('');
  const [question, setQuestion] = useState(board.questions[0]?.question_id ?? '');
  const [openId, setOpenId] = useState(f.versions[0]?.recipe_id ?? '');
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const act = async (fn: () => Promise<unknown>, done: string) => {
    setErr(''); setMsg(''); setBusy(true);
    try { await fn(); await onChanged(); setMsg(done); } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  const save = (then?: 'try') => act(async () => {
    const { recipe_id } = await api.saveRecipe(f.id, plan, write, note);
    if (then) await api.tryRecipe(recipe_id, question);
    setOpenId(recipe_id); setNote('');
  }, then ? '存好了，正在试写' : '存好了，还没有用上');
  const use = (r: Recipe | null) => {
    const ask = r ? `以后「${f.label}」都照第 ${r.no} 版写？${r.trial?.status === 'done' ? '' : '这一版还没有试写成过。'}` : `「${f.label}」换回系统自带的要求？自己写的几版都留着。`;
    if (window.confirm(ask)) act(() => api.useRecipe(f.id, r?.recipe_id ?? null), r ? '换好了，下一篇稿开始照这个写' : '换回系统自带的了');
  };
  const load = (r: { plan: string; write: string }) => { setPlan(r.plan); setWrite(r.write); setMsg('放进上面的框里了，改完要存'); };
  const open = f.versions.find((v) => v.recipe_id === openId);
  const canTry = !!question && !board.blocked;
  return <>
    {err && <div className="error">{err}</div>}
    {msg && <div className="ok">{msg}</div>}
    <section className="dash-card">
      <header><div><h2>「{f.label}」怎么写</h2><p className="muted">适合发在{f.where}，正文 {f.chars[0]} 到 {f.chars[1]} 字。现在用的是{used ? `自己改的第 ${used.no} 版` : '系统自带的'}</p></div>
        {used && <button className="btn" disabled={busy} onClick={() => use(null)}>换回系统自带的</button>}</header>
      <form className="form-col recipe-form" onSubmit={(e) => { e.preventDefault(); save(); }}>
        <label>定提纲时怎么想<textarea rows={3} maxLength={board.plan_max} value={plan} onChange={(e) => setPlan(e.target.value)} />
          <small className="muted">「points」是提纲里的几个要点</small></label>
        <label>写的时候怎么写<textarea rows={10} maxLength={board.write_max} value={write} onChange={(e) => setWrite(e.target.value)} />
          <small className="muted">「{'{brand}'}」会换成品牌名。{write.length}/{board.write_max} 字</small></label>
        <label>这次改了什么<input maxLength={200} placeholder="选填，方便以后找，例如：每段短一点" value={note} onChange={(e) => setNote(e.target.value)} /></label>
        <label>拿哪个问题试写<select value={question} onChange={(e) => setQuestion(e.target.value)}>
          {!board.questions.length && <option value="">还没有定稿的问题</option>}
          {board.questions.map((q) => <option key={q.question_id} value={q.question_id}>{q.text}</option>)}</select></label>
        {board.blocked && <div className="warn">{board.blocked}</div>}
        <div className="row-acts"><button type="button" className="btn btn-primary" disabled={busy || !canTry} onClick={() => save('try')}>存下来，试写一篇</button>
          <button className="btn" disabled={busy}>只存</button><button type="button" className="btn" onClick={() => load(f.own)}>填回系统自带的文字</button></div>
      </form>
    </section>
    <h2>改过的几版</h2>
    {!f.versions.length ? <div className="empty">还没有改过</div> : (
      <div className="table-scroll"><table><thead><tr><th>版本</th><th>谁改的</th><th>试写</th><th /></tr></thead>
        <tbody>{f.versions.map((r) => (
          <tr key={r.recipe_id}><td>第 {r.no} 版 {r.in_use && <span className="badge badge-green">正在用</span>}{r.note && <div className="muted">{r.note}</div>}</td>
            <td>{r.created_by}<div className="muted">{fmtTime(r.created_at)}</div></td>
            <td>{!r.trial ? <span className="muted">还没试写</span> : trying(r) ? <span className="badge badge-amber">正在写</span> : r.trial.status === 'done' ? <button className="link" onClick={() => setOpenId(r.recipe_id)}>看结果</button> : <button className="link" onClick={() => setOpenId(r.recipe_id)}>没有成</button>}</td>
            <td><div className="row-acts" style={{ justifyContent: 'flex-end' }}>
              {!trying(r) && <button className="btn" disabled={busy || !canTry} onClick={() => { setOpenId(r.recipe_id); act(() => api.tryRecipe(r.recipe_id, question), '正在试写'); }}>{r.trial ? '再试一次' : '试写'}</button>}
              <button className="btn" onClick={() => load(r)}>拿来改</button>
              {!r.in_use && <button className="btn btn-primary" disabled={busy} onClick={() => use(r)}>用这一版</button>}</div></td></tr>))}
        </tbody></table></div>)}
    {open?.trial && <><h2>第 {open.no} 版试写的结果</h2><Trial r={open} /></>}
  </>;
}

/** 品牌资料 › 写稿要求：自己改每种稿型怎么写，先试写，满意再用。 */
export default function Recipes() {
  const [board, setBoard] = useState<RecipeBoard | null>(null);
  const [fmt, setFmt] = useState<string>('qa');
  const [err, setErr] = useState('');
  const load = () => api.recipes().then(setBoard);
  useEffect(() => { load().catch((e) => setErr(errText(e))); }, []);
  const busy = !!board?.formats.some((f) => f.versions.some(trying));
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(() => { load().catch(() => undefined); }, POLL_MS);
    return () => clearInterval(t);
  }, [busy]);
  const f = board?.formats.find((x) => x.id === fmt);
  return (
    <div>
      <h1 className="page-title">稿子要写成什么样？</h1>
      <div className="page-sub">每种稿型可以有自己的写法。先存一版试写一篇，满意了再用，不满意随时换回来。资料核对、广告法用词、字数和两人审核在这里关不掉。</div>
      {err && <div className="error">{err}</div>}
      {!board ? !err && <div className="empty">正在读取…</div> : <>
        <div className="toolbar"><Seg label="哪种稿" value={fmt} onChange={setFmt} options={board.formats.map((x) => [x.id, x.label])} /></div>
        {f && <Editor key={f.id} f={f} board={board} onChanged={load} />}
      </>}
    </div>
  );
}
