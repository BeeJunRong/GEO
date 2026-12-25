import { useEffect, useState } from 'react';
import { api, type GenQuestions, type Template } from '../api';
import { Drawer, Seg, errText } from './ui';

type Way = 'template' | 'ai' | 'typed';

/** 出题结果：要几题、加了几题、少几题，没进题库的每一题写明原因。 */
function GenResult({ res }: { res: GenQuestions }) {
  return (
    <div className="note-box">
      <div>要 {res.asked} 题，加进备选库 <b>{res.added}</b> 题{res.missing > 0 ? <>，<b>少 {res.missing} 题</b></> : null}。带品牌名的占 {Math.round(res.brand_ratio * 100)}%。</div>
      {res.missing > 0 && <div className="muted">已经让模型补过一次，还是不够。可以把目标客户和场景写具体一点再出一次，或者自己写。</div>}
      {res.not_given > 0 && <div className="muted">模型少给了 {res.not_given} 题（两次合计）。</div>}
      {res.warnings.map((w) => <div className="muted" key={w}>{w}</div>)}
      {res.rejected.length > 0 && <details open={res.missing > 0}>
        <summary>{res.rejected.length} 题不合格，没有进题库</summary>
        <table><thead><tr><th>题目</th><th>原因</th></tr></thead>
          <tbody>{res.rejected.map((r, i) => <tr key={i}><td>{r.text}</td><td>{r.reason}</td></tr>)}</tbody></table>
      </details>}
    </div>
  );
}

function ByTemplate({ onDone }: { onDone: (msg: string) => void }) {
  const [list, setList] = useState<{ key: string; name: string }[]>([]);
  const [t, setT] = useState<Template | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [more, setMore] = useState({ avoid: true, asks: true });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  useEffect(() => { api.templates().then(setList).catch((e) => setErr(errText(e))); }, []);
  const open = async (key: string) => {
    setErr('');
    try { const d = await api.template(key); setT(d); setPicked(new Set(d.questions.filter((q) => !q.have).map((q) => q.text))); } catch (e) { setErr(errText(e)); }
  };
  const flip = (text: string) => setPicked((s) => { const n = new Set(s); if (!n.delete(text)) n.add(text); return n; });
  const use = async () => {
    setErr(''); setBusy(true);
    try {
      const r = await api.useTemplate(t!.key, [...picked], more.avoid, more.asks);
      onDone(`加了 ${r.added} 题到备选库${r.skipped ? `，${r.skipped} 题重复没有加` : ''}${r.avoid ? `，${r.avoid} 个不能写的词` : ''}${r.asks ? `，${r.asks} 项要补的资料` : ''}`);
    } catch (e) { setErr(errText(e)); setBusy(false); }
  };
  return <>
    <p className="muted">选一个最接近的行业，先看再加。题目里的品类和品牌名已经换成你们的。</p>
    <div className="chips">{list.map((x) => <button key={x.key} className="btn" aria-pressed={t?.key === x.key} onClick={() => open(x.key)}>{x.name}</button>)}</div>
    {err && <div className="error">{err}</div>}
    {t && <>
      {t.note && <div className="note-box">{t.note}</div>}
      <h3>问题，勾上的会加进备选库</h3>
      <ul className="tpl-list">{t.questions.map((q) => (
        <li key={q.text}><label><input type="checkbox" checked={picked.has(q.text)} disabled={q.have} onChange={() => flip(q.text)} />{q.text}</label>
          <small className="muted">{q.have ? '已经有差不多的' : q.layer_name}</small></li>))}</ul>
      <label className="tpl-more"><input type="checkbox" checked={more.avoid} onChange={(e) => setMore({ ...more, avoid: e.target.checked })} />
        <span>这些词写稿时不许用：{t.avoid.map((w) => w.text).join('、')}</span></label>
      <label className="tpl-more"><input type="checkbox" checked={more.asks} onChange={(e) => setMore({ ...more, asks: e.target.checked })} />
        <span>这些资料记进「缺什么资料」，请客户补：{t.asks.join('、')}</span></label>
      <button className="btn btn-primary" disabled={busy || (!picked.size && !more.avoid && !more.asks)} onClick={use}>{busy ? '正在加…' : `加上（${picked.size} 题）`}</button>
    </>}
  </>;
}

function Strategy({value, change}: {value: string; change: (s: string) => void}) {
  return <label>提问策略<select value={value} onChange={e => change(e.target.value)}>
    <option value="natural">自然原题</option><option value="scenario">消费者场景</option>
    <option value="structured">结构化提问</option>
  </select></label>;
}

function ByAi({ onAdded }: { onAdded: () => void }) {
  const [strategy, setStrategy] = useState('natural');
  const [f, setF] = useState({ competitor: '', audience: '', scene: '', count: 10 });
  const [res, setRes] = useState<GenQuestions | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const go = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setRes(null); setBusy(true);
    try { setRes(await api.genQuestions({ strategy, competitor: f.competitor || undefined, audience: f.audience || undefined, scene: f.scene || undefined, count: f.count })); onAdded(); }
    catch (x) { setErr(errText(x)); }
    setBusy(false);
  };
  return <>
    <p className="muted">要先在品牌名旁边的 ✎ 里填好品类。每题都由程序检查，不合格的不加。</p>
    {err && <div className="error">{err}</div>}
    <form className="form-col" onSubmit={go}>
      <Strategy value={strategy} change={setStrategy} />
      <label>目标客户（可以不填）<input placeholder="养宠物的上班族" value={f.audience} onChange={(e) => setF({ ...f, audience: e.target.value })} /></label>
      <label>使用场景（可以不填）<input placeholder="小户型、铺了地毯" value={f.scene} onChange={(e) => setF({ ...f, scene: e.target.value })} /></label>
      <label>竞品（可以不填，写到它们的题不要）<input placeholder="几个用顿号隔开" value={f.competitor} onChange={(e) => setF({ ...f, competitor: e.target.value })} /></label>
      <label>要几题<input type="number" min={1} max={30} value={f.count} onChange={(e) => setF({ ...f, count: Number(e.target.value) })} /></label>
      <div><button className="btn btn-primary" disabled={busy}>{busy ? '正在出题，要几十秒…' : '出题'}</button></div>
    </form>
    {res && <div style={{ marginTop: 16 }}><GenResult res={res} /></div>}
  </>;
}

function Typed({ onDone }: { onDone: (msg: string) => void }) {
  const [strategy, setStrategy] = useState('natural');
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const go = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setBusy(true);
    try {
      const r = await api.batchAddQuestions('candidate', text.split('\n').map((s) => s.trim()).filter(Boolean), strategy);
      onDone(`加了 ${r.added} 题到备选库${r.skipped ? `，${r.skipped} 题重复没有加` : ''}${r.unsorted ? `。有 ${r.unsorted} 题分不出是哪一类，标了「待分类」，请在表里选` : ''}${r.flagged ? `。有 ${r.flagged} 题要再看一眼，原因写在题目下面` : ''}`);
    } catch (x) { setErr(errText(x)); setBusy(false); }
  };
  return <form className="form-col" onSubmit={go}>
    {err && <div className="error">{err}</div>}
    <Strategy value={strategy} change={setStrategy} />
    <label>一行一题，照客户平时说话的样子写<textarea required rows={10} value={text} onChange={(e) => setText(e.target.value)} /></label>
    <div><button className="btn btn-primary" disabled={busy}>加上</button></div>
  </form>;
}

/** 加问题的三种办法。都先进备选库，挑过再加入标准库。 */
export default function AddQuestions({ onClose, onAdded }: { onClose: () => void; onAdded: (msg: string) => void }) {
  const [way, setWay] = useState<Way>('template');
  const done = (msg: string) => { onAdded(msg); onClose(); };
  return (
    <Drawer title="加问题" onClose={onClose}>
      <Seg label="怎么加" value={way} onChange={setWay} options={[['template', '用行业模板'], ['ai', '让 AI 出'], ['typed', '自己写']]} />
      {way === 'template' ? <ByTemplate onDone={done} /> : way === 'ai' ? <ByAi onAdded={() => onAdded('')} /> : <Typed onDone={done} />}
    </Drawer>
  );
}
